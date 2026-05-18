const container = document.querySelector("#instances");
const refreshButton = document.querySelector("#refresh");

async function refreshInstances() {
  if (!container) return;
  refreshButton?.setAttribute("disabled", "disabled");
  try {
    const response = await fetch("/api/instances", { headers: { Accept: "application/json" } });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || "刷新失败");
    for (const instance of payload.instances) {
      updateCard(instance);
    }
  } catch (error) {
    showGlobalError(error.message);
  } finally {
    refreshButton?.removeAttribute("disabled");
  }
}

async function operate(card, action) {
  const id = card.dataset.id;
  const buttons = card.querySelectorAll("button");
  buttons.forEach((button) => button.setAttribute("disabled", "disabled"));
  setCardError(card, "");
  try {
    const response = await fetch(`/api/instances/${id}/${action}`, {
      method: "POST",
      headers: { Accept: "application/json" },
    });
    const payload = await response.json();
    if (!response.ok || !payload.ok) throw new Error(payload.detail || payload.error || "操作失败");
    updateCard(payload.instance);
    if (payload.message) setCardError(card, payload.message);
  } catch (error) {
    setCardError(card, error.message);
  } finally {
    buttons.forEach((button) => button.removeAttribute("disabled"));
  }
}

function updateCard(instance) {
  const card = container.querySelector(`[data-id="${instance.id}"]`);
  if (!card) return;
  card.querySelector("h2").textContent = instance.name;
  card.querySelector(".status").textContent = instance.statusLabel || instance.status;
  const autoRestartButton = card.querySelector('[data-action="auto_restart"]');
  if (autoRestartButton) autoRestartButton.disabled = Boolean(instance.autoRestartRunning);
  setCardError(card, instance.error || "");
}

function setCardError(card, message) {
  const error = card.querySelector(".error-text");
  if (error) error.textContent = message;
}

function showGlobalError(message) {
  for (const card of container.querySelectorAll(".instance-card")) {
    setCardError(card, message);
  }
}

container?.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const card = button.closest(".instance-card");
  operate(card, button.dataset.action);
});

refreshButton?.addEventListener("click", refreshInstances);
setInterval(refreshInstances, 10000);
refreshInstances();
