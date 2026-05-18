from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from mcsm_controller.app import create_app
from mcsm_controller.automation import execute_auto_restart
from mcsm_controller.auth import hash_password
from mcsm_controller.database import Base, get_db
from mcsm_controller.mcsm_client import McsmClient
from mcsm_controller.models import Account, InstancePermission, McsmSettings


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    app = create_app()

    def override_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as test_client:
        yield test_client


def create_account(db: Session, username: str, role: str, password: str = "password123") -> Account:
    account = Account(username=username, role=role, password_hash=hash_password(password))
    db.add(account)
    db.commit()
    db.refresh(account)
    return account


def login(client: TestClient, username: str, password: str = "password123") -> None:
    response = client.post(
        "/login",
        data={"username": username, "password": password},
        follow_redirects=False,
    )
    assert response.status_code == 303


def test_setup_flow_initializes_admin(client: TestClient, db_session: Session) -> None:
    response = client.get("/", follow_redirects=False)
    assert response.status_code in {302, 307}
    assert response.headers["location"] == "/setup"

    response = client.post(
        "/setup",
        data={"username": "admin", "password": "password123"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/admin"
    admin = db_session.scalar(select(Account).where(Account.role == "admin"))
    assert admin is not None
    assert admin.username == "admin"


def test_login_rejects_bad_password(client: TestClient, db_session: Session) -> None:
    create_account(db_session, "admin", "admin")

    response = client.post(
        "/login",
        data={"username": "admin", "password": "wrong-password"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_admin_can_save_settings_and_user(client: TestClient, db_session: Session) -> None:
    create_account(db_session, "admin", "admin")
    login(client, "admin")

    response = client.post(
        "/admin/settings",
        data={"base_url": "http://mcsm.example.com/", "api_key": "secret"},
        follow_redirects=False,
    )
    assert response.status_code == 303

    response = client.post(
        "/admin/user",
        data={"username": "operator", "password": "password123"},
        follow_redirects=False,
    )
    assert response.status_code == 303

    settings = db_session.scalar(select(McsmSettings))
    user = db_session.scalar(select(Account).where(Account.role == "user"))
    assert settings is not None
    assert settings.base_url == "http://mcsm.example.com"
    assert settings.api_key == "secret"
    assert user is not None
    assert user.username == "operator"


def test_user_only_sees_authorized_instances(client: TestClient, db_session: Session, monkeypatch) -> None:
    create_account(db_session, "admin", "admin")
    create_account(db_session, "operator", "user")
    db_session.add(McsmSettings(base_url="http://mcsm.example.com", api_key="secret"))
    db_session.add(
        InstancePermission(
            daemon_id="daemon-a",
            daemon_name="Node A",
            instance_uuid="inst-a",
            instance_name="Survival",
            can_restart=True,
            can_kill=True,
            can_auto_restart=True,
        )
    )
    db_session.add(
        InstancePermission(
            daemon_id="daemon-a",
            daemon_name="Node A",
            instance_uuid="inst-b",
            instance_name="Hidden",
        )
    )
    db_session.commit()

    class FakeMcsmClient:
        def __init__(self, settings):
            self.settings = settings

        async def instance_detail(self, daemon_id, instance_uuid):
            return type(
                "Detail",
                (),
                {"name": f"name-{instance_uuid}", "status": "3"},
            )()

    monkeypatch.setattr("mcsm_controller.routes.McsmClient", FakeMcsmClient)
    login(client, "operator")

    response = client.get("/api/instances")

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["instances"]) == 1
    assert payload["instances"][0]["uuid"] == "inst-a"
    assert payload["instances"][0]["canRestart"] is True
    assert payload["instances"][0]["canKill"] is True
    assert payload["instances"][0]["canAutoRestart"] is True
    assert payload["instances"][0]["status"] == "3"
    assert payload["instances"][0]["statusLabel"] == "运行中"


def test_user_cannot_perform_unallowed_action(client: TestClient, db_session: Session) -> None:
    create_account(db_session, "admin", "admin")
    create_account(db_session, "operator", "user")
    permission = InstancePermission(
        daemon_id="daemon-a",
        instance_uuid="inst-a",
        instance_name="Survival",
        can_restart=True,
        can_stop=False,
    )
    db_session.add(permission)
    db_session.commit()
    db_session.refresh(permission)
    login(client, "operator")

    response = client.post(f"/api/instances/{permission.id}/stop")

    assert response.status_code == 403


def test_dashboard_renders_chinese_status(client: TestClient, db_session: Session) -> None:
    create_account(db_session, "admin", "admin")
    create_account(db_session, "operator", "user")
    db_session.add(
        InstancePermission(
            daemon_id="daemon-a",
            daemon_name="Node A",
            instance_uuid="inst-a",
            instance_name="Survival",
            can_restart=True,
            last_status="0",
        )
    )
    db_session.commit()
    login(client, "operator")

    response = client.get("/dashboard")

    assert response.status_code == 200
    assert "未运行" in response.text


def test_user_can_kill_authorized_instance(client: TestClient, db_session: Session, monkeypatch) -> None:
    create_account(db_session, "admin", "admin")
    create_account(db_session, "operator", "user")
    db_session.add(McsmSettings(base_url="http://mcsm.example.com", api_key="secret"))
    permission = InstancePermission(
        daemon_id="daemon-a",
        instance_uuid="inst-a",
        instance_name="Survival",
        can_kill=True,
    )
    db_session.add(permission)
    db_session.commit()
    db_session.refresh(permission)
    calls = []

    class FakeMcsmClient:
        def __init__(self, settings):
            self.settings = settings

        async def operate(self, daemon_id, instance_uuid, action):
            calls.append((daemon_id, instance_uuid, action))
            return {"status": 200}

        async def instance_detail(self, daemon_id, instance_uuid):
            return type("Detail", (), {"name": "Survival", "status": "stopped"})()

    monkeypatch.setattr("mcsm_controller.routes.McsmClient", FakeMcsmClient)
    login(client, "operator")

    response = client.post(f"/api/instances/{permission.id}/kill")

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert calls == [("daemon-a", "inst-a", "kill")]


def test_user_can_start_auto_restart_job(client: TestClient, db_session: Session, monkeypatch) -> None:
    create_account(db_session, "admin", "admin")
    create_account(db_session, "operator", "user")
    permission = InstancePermission(
        daemon_id="daemon-a",
        instance_uuid="inst-a",
        instance_name="Survival",
        can_auto_restart=True,
        last_status="3",
    )
    db_session.add(permission)
    db_session.commit()
    db_session.refresh(permission)
    started_ids = []

    def fake_start_auto_restart_job(permission_id):
        started_ids.append(permission_id)
        return True

    monkeypatch.setattr("mcsm_controller.routes.start_auto_restart_job", fake_start_auto_restart_job)
    monkeypatch.setattr("mcsm_controller.routes.is_auto_restart_running", lambda permission_id: False)
    login(client, "operator")

    response = client.post(f"/api/instances/{permission.id}/auto_restart")

    assert response.status_code == 200
    assert response.json()["message"] == "自动重启已开始"
    assert started_ids == [permission.id]


def test_sync_instances_uses_mcsm_client(client: TestClient, db_session: Session, monkeypatch) -> None:
    create_account(db_session, "admin", "admin")
    db_session.add(McsmSettings(base_url="http://mcsm.example.com", api_key="secret"))
    db_session.commit()

    class FakeInstance:
        daemon_id = "daemon-a"
        daemon_name = "Node A"
        uuid = "inst-a"
        name = "Survival"
        status = "stopped"

    class FakeMcsmClient:
        def __init__(self, settings):
            self.settings = settings

        async def list_instances(self):
            return [FakeInstance()]

    monkeypatch.setattr("mcsm_controller.routes.McsmClient", FakeMcsmClient)
    login(client, "admin")

    response = client.post("/admin/sync", follow_redirects=False)

    assert response.status_code == 303
    permission = db_session.scalar(select(InstancePermission))
    assert permission is not None
    assert permission.daemon_id == "daemon-a"
    assert permission.instance_uuid == "inst-a"
    assert permission.last_status == "stopped"


@pytest.mark.anyio
async def test_mcsm_client_maps_kill_endpoint(monkeypatch) -> None:
    calls = []

    async def fake_get(self, path, params=None):
        calls.append((path, params))
        return {"status": 200}

    monkeypatch.setattr(McsmClient, "get", fake_get)
    client = McsmClient(McsmSettings(base_url="http://mcsm.example.com", api_key="secret"))

    await client.operate("daemon-a", "inst-a", "kill")

    assert calls == [
        (
            "/api/protected_instance/kill",
            {"daemonId": "daemon-a", "uuid": "inst-a"},
        )
    ]


class FakeDetail:
    def __init__(self, status: str):
        self.name = "Survival"
        self.status = status


class FakeAutoRestartClient:
    def __init__(self, statuses: list[str]):
        self.statuses = statuses
        self.calls = []

    async def instance_detail(self, daemon_id, instance_uuid):
        self.calls.append(("detail", daemon_id, instance_uuid))
        return FakeDetail(self.statuses.pop(0))

    async def operate(self, daemon_id, instance_uuid, action):
        self.calls.append((action, daemon_id, instance_uuid))
        return {"status": 200}


async def no_sleep(seconds: float) -> None:
    return None


@pytest.mark.anyio
async def test_auto_restart_starts_when_already_stopped() -> None:
    client = FakeAutoRestartClient(["0", "2"])
    statuses = []

    await execute_auto_restart(
        client,
        "daemon-a",
        "inst-a",
        sleep=no_sleep,
        update_status=statuses.append,
    )

    assert [call[0] for call in client.calls] == ["detail", "start", "detail"]
    assert statuses == ["0", "2"]


@pytest.mark.anyio
async def test_auto_restart_stops_then_starts_when_running() -> None:
    client = FakeAutoRestartClient(["3", "1", "0", "2"])
    statuses = []

    await execute_auto_restart(
        client,
        "daemon-a",
        "inst-a",
        wait_seconds=2,
        poll_interval=1,
        sleep=no_sleep,
        update_status=statuses.append,
    )

    assert [call[0] for call in client.calls] == ["detail", "stop", "detail", "detail", "start", "detail"]
    assert statuses == ["3", "1", "0", "2"]


@pytest.mark.anyio
async def test_auto_restart_kills_when_stop_times_out() -> None:
    client = FakeAutoRestartClient(["3", "3", "3", "2"])
    statuses = []

    await execute_auto_restart(
        client,
        "daemon-a",
        "inst-a",
        wait_seconds=2,
        poll_interval=1,
        sleep=no_sleep,
        update_status=statuses.append,
    )

    assert [call[0] for call in client.calls] == ["detail", "stop", "detail", "detail", "kill", "start", "detail"]
    assert statuses == ["3", "3", "3", "2"]
