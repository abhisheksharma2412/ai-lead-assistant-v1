(function () {
  var cfg = window.AILeadAssistantConfig || {};
  var apiBase = cfg.apiBase || window.location.origin;
  var tenantId = cfg.tenantId;
  if (!tenantId) {
    // eslint-disable-next-line no-console
    console.error("AILeadAssistantConfig.tenantId is required.");
    return;
  }

  var key = "ai_lead_session_" + tenantId;
  var sessionId = localStorage.getItem(key);
  if (!sessionId) {
    sessionId = "w_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2, 8);
    localStorage.setItem(key, sessionId);
  }

  var root = document.createElement("div");
  root.id = "ai-lead-widget-root";
  root.innerHTML = `
    <style>
      #ai-lead-widget-root { position: fixed; right: 20px; bottom: 20px; z-index: 99999; font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif; }
      #aiw-toggle { background: #111827; color: #fff; border: none; border-radius: 999px; padding: 12px 16px; cursor: pointer; box-shadow: 0 8px 24px rgba(0,0,0,.22); }
      #aiw-panel { width: 320px; height: 460px; background: #fff; border: 1px solid #e5e7eb; border-radius: 14px; overflow: hidden; display: none; box-shadow: 0 20px 50px rgba(0,0,0,.2); margin-top: 10px; }
      #aiw-header { padding: 12px 14px; font-weight: 700; background: #111827; color: #fff; }
      #aiw-messages { height: 350px; overflow-y: auto; padding: 10px; background: #f9fafb; }
      .aiw-msg { margin: 8px 0; max-width: 85%; padding: 8px 10px; border-radius: 10px; font-size: 14px; line-height: 1.3; white-space: pre-wrap; }
      .aiw-user { margin-left: auto; background: #111827; color: #fff; }
      .aiw-bot { margin-right: auto; background: #e5e7eb; color: #111827; }
      #aiw-input-wrap { display: flex; gap: 6px; padding: 10px; border-top: 1px solid #e5e7eb; }
      #aiw-input { flex: 1; border: 1px solid #d1d5db; border-radius: 8px; padding: 10px; font-size: 14px; outline: none; }
      #aiw-send { border: none; border-radius: 8px; background: #2563eb; color: #fff; padding: 0 12px; cursor: pointer; }
    </style>
    <button id="aiw-toggle">Chat with us</button>
    <div id="aiw-panel">
      <div id="aiw-header">Assistant</div>
      <div id="aiw-messages"></div>
      <div id="aiw-input-wrap">
        <input id="aiw-input" placeholder="Type your message..." />
        <button id="aiw-send">Send</button>
      </div>
    </div>
  `;
  document.body.appendChild(root);

  var toggle = root.querySelector("#aiw-toggle");
  var panel = root.querySelector("#aiw-panel");
  var messages = root.querySelector("#aiw-messages");
  var input = root.querySelector("#aiw-input");
  var send = root.querySelector("#aiw-send");

  function addMessage(text, cls) {
    var el = document.createElement("div");
    el.className = "aiw-msg " + cls;
    el.textContent = text;
    messages.appendChild(el);
    messages.scrollTop = messages.scrollHeight;
  }

  async function sendMessage() {
    var text = (input.value || "").trim();
    if (!text) return;
    input.value = "";
    addMessage(text, "aiw-user");

    try {
      var res = await fetch(apiBase + "/chat/widget", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          tenant_id: tenantId,
          session_id: sessionId,
          message: text
        })
      });

      if (!res.ok) {
        addMessage("Sorry, I couldn't process that right now.", "aiw-bot");
        return;
      }
      var data = await res.json();
      addMessage(data.reply || "How can I help?", "aiw-bot");
    } catch (err) {
      addMessage("Network error. Please try again.", "aiw-bot");
    }
  }

  toggle.addEventListener("click", function () {
    panel.style.display = panel.style.display === "block" ? "none" : "block";
  });
  send.addEventListener("click", sendMessage);
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter") sendMessage();
  });
})();
