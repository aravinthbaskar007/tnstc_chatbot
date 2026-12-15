/**
 * Chatbot UI controller for TNSTC AI.
 * - Uses safe DOM construction (never raw innerHTML with model output)
 * - Supports Enter-to-send, Shift+Enter newline, suggested chips, session history,
 *   typing indicator, character limit from /api/config, and error toasts.
 */
(function () {
  "use strict";

  const SESSION_KEY = "tnstc_ai_session_id";
  const HISTORY_KEY = "tnstc_ai_chat_history";
  const API_BASE = (document.body && document.body.dataset.apiBase) || "";

  let maxLength = 500;
  let isSending = false;
  let history = [];

  function t(key) {
    if (window.TNSTC_I18N && typeof window.TNSTC_I18N.t === "function") {
      return window.TNSTC_I18N.t(key);
    }
    return key;
  }

  function lang() {
    if (window.TNSTC_I18N && typeof window.TNSTC_I18N.getLanguage === "function") {
      return window.TNSTC_I18N.getLanguage();
    }
    return "en";
  }

  function showToast(msg, isError = false) {
    if (window.TNSTC_UI && typeof window.TNSTC_UI.showToast === "function") {
      window.TNSTC_UI.showToast(msg, isError);
    }
  }

  function getSessionId() {
    let sid = null;
    try {
      sid = localStorage.getItem(SESSION_KEY);
    } catch (_err) {
      sid = null;
    }
    if (!sid) {
      sid =
        window.crypto && typeof window.crypto.randomUUID === "function"
          ? window.crypto.randomUUID()
          : `sess-${Date.now()}-${Math.random().toString(16).slice(2)}`;
      try {
        localStorage.setItem(SESSION_KEY, sid);
      } catch (_err) {
        // Ignore storage errors
      }
    }
    return sid;
  }

  function loadLocalHistory() {
    try {
      const raw = localStorage.getItem(HISTORY_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed : [];
    } catch (_err) {
      return [];
    }
  }

  function saveLocalHistory() {
    try {
      localStorage.setItem(HISTORY_KEY, JSON.stringify(history.slice(-24)));
    } catch (_err) {
      // Ignore storage errors
    }
  }

  /**
   * Safely format inline **bold** and https:// links using DOM text nodes (XSS-safe).
   */
  function appendInlineFormattedText(parent, text) {
    const tokenRegex = /(\*\*[^*]+\*\*|https:\/\/[^\s)<]+)/g;
    let lastIndex = 0;
    let match;

    while ((match = tokenRegex.exec(text)) !== null) {
      if (match.index > lastIndex) {
        parent.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
      }
      const token = match[0];
      if (token.startsWith("**") && token.endsWith("**")) {
        const strong = document.createElement("strong");
        strong.textContent = token.slice(2, -2);
        parent.appendChild(strong);
      } else if (token.startsWith("https://")) {
        const anchor = document.createElement("a");
        anchor.href = token;
        anchor.textContent = token;
        anchor.target = "_blank";
        anchor.rel = "noopener noreferrer";
        parent.appendChild(anchor);
      }
      lastIndex = tokenRegex.lastIndex;
    }

    if (lastIndex < text.length) {
      parent.appendChild(document.createTextNode(text.slice(lastIndex)));
    }
  }

  /**
   * Render basic Markdown (paragraphs, bullet lists, bold, https links) safely without innerHTML.
   */
  function renderSafeMarkdown(container, rawText) {
    const lines = String(rawText || "").replace(/\r\n/g, "\n").split("\n");
    let currentList = null;

    lines.forEach((line) => {
      const trimmed = line.trim();
      if (!trimmed) {
        currentList = null;
        return;
      }

      if (/^[-*•]\s+/.test(trimmed)) {
        if (!currentList) {
          currentList = document.createElement("ul");
          container.appendChild(currentList);
        }
        const li = document.createElement("li");
        appendInlineFormattedText(li, trimmed.replace(/^[-*•]\s+/, ""));
        currentList.appendChild(li);
      } else {
        currentList = null;
        const p = document.createElement("p");
        appendInlineFormattedText(p, trimmed);
        container.appendChild(p);
      }
    });
  }

  function appendBubble(entry) {
    const box = document.getElementById("chatMessages");
    if (!box) return;

    const bubble = document.createElement("div");
    bubble.className =
      entry.role === "user" ? "chat-bubble chat-bubble--user" : "chat-bubble chat-bubble--assistant";

    if (entry.role === "user") {
      bubble.textContent = entry.content;
    } else {
      renderSafeMarkdown(bubble, entry.content);
      if (entry.metaText) {
        const meta = document.createElement("div");
        meta.className = "chat-bubble-meta";
        meta.textContent = entry.metaText;
        bubble.appendChild(meta);
      }
    }

    box.appendChild(bubble);
    box.scrollTop = box.scrollHeight;
  }

  function renderAllMessages() {
    const box = document.getElementById("chatMessages");
    if (!box) return;
    box.replaceChildren();

    // Always show localized welcome bubble first
    appendBubble({
      role: "assistant",
      content: t("chatbot.welcome"),
    });

    history.forEach((msg) => appendBubble(msg));
  }

  function renderSuggestedChips() {
    const wrap = document.getElementById("suggestedChips");
    if (!wrap) return;
    wrap.replaceChildren();
    const questions = t("chatbot.suggested_questions");
    if (!Array.isArray(questions)) return;

    questions.forEach((q) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip-btn";
      btn.textContent = q;
      btn.addEventListener("click", () => {
        const input = document.getElementById("chatInput");
        if (!input || isSending) return;
        input.value = q;
        updateCharCounter();
        sendChatMessage(q);
      });
      wrap.appendChild(btn);
    });
  }

  function updateCharCounter() {
    const input = document.getElementById("chatInput");
    const counter = document.getElementById("chatCharCounter");
    if (!input || !counter) return;
    const len = input.value.length;
    counter.textContent = `${len} / ${maxLength}`;
    counter.classList.toggle("is-limit", len >= maxLength);
  }

  function setLoadingState(loading) {
    isSending = loading;
    const sendBtn = document.getElementById("chatSendBtn");
    const typing = document.getElementById("typingIndicator");
    if (sendBtn) sendBtn.disabled = loading;
    if (typing) typing.hidden = !loading;
    const box = document.getElementById("chatMessages");
    if (box) box.scrollTop = box.scrollHeight;
  }

  async function sendChatMessage(rawText) {
    if (isSending) return;
    const message = String(rawText || "").trim();
    if (!message) {
      showToast(t("chatbot.error_empty"), true);
      return;
    }
    if (message.length > maxLength) {
      showToast(t("chatbot.error_too_long"), true);
      return;
    }

    const input = document.getElementById("chatInput");
    if (input) {
      input.value = "";
      updateCharCounter();
    }

    const userEntry = { role: "user", content: message };
    history.push(userEntry);
    saveLocalHistory();
    appendBubble(userEntry);

    setLoadingState(true);
    try {
      const response = await fetch(`${API_BASE}/api/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message,
          language: lang(),
          session_id: getSessionId(),
        }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        const errMsg = (data.error && data.error.message) || t("chatbot.error_generic");
        showToast(errMsg, true);
        const errBubble = { role: "assistant", content: errMsg };
        history.push(errBubble);
        saveLocalHistory();
        appendBubble(errBubble);
        return;
      }

      const metaText =
        typeof data.matched_records === "number"
          ? `${t("chatbot.meta_records")}: ${data.matched_records}`
          : "";
      const botEntry = {
        role: "assistant",
        content: data.reply || t("chatbot.error_generic"),
        metaText,
      };
      history.push(botEntry);
      saveLocalHistory();
      appendBubble(botEntry);
    } catch (_err) {
      const fallback = t("chatbot.error_generic");
      showToast(fallback, true);
      const errEntry = { role: "assistant", content: fallback };
      history.push(errEntry);
      saveLocalHistory();
      appendBubble(errEntry);
    } finally {
      setLoadingState(false);
    }
  }

  async function clearConversation() {
    history = [];
    saveLocalHistory();
    renderAllMessages();
    try {
      await fetch(`${API_BASE}/api/chat/clear`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: getSessionId() }),
      });
    } catch (_err) {
      // Ignore clear errors if offline
    }
    showToast(t("chatbot.cleared_toast"));
  }

  function initChat() {
    const chatForm = document.getElementById("chatForm");
    if (!chatForm) return;

    const input = document.getElementById("chatInput");
    const clearBtn = document.getElementById("clearChatBtn");

    history = loadLocalHistory();
    renderAllMessages();
    renderSuggestedChips();
    updateCharCounter();

    if (input) {
      input.addEventListener("input", updateCharCounter);
      input.addEventListener("keydown", (evt) => {
        if (evt.key === "Enter" && !evt.shiftKey) {
          evt.preventDefault();
          sendChatMessage(input.value);
        }
      });
    }

    chatForm.addEventListener("submit", (evt) => {
      evt.preventDefault();
      if (input) sendChatMessage(input.value);
    });

    if (clearBtn) {
      clearBtn.addEventListener("click", clearConversation);
    }
  }

  window.addEventListener("tnstc:configloaded", (evt) => {
    const cfg = evt.detail || {};
    if (typeof cfg.max_message_length === "number" && cfg.max_message_length > 0) {
      maxLength = cfg.max_message_length;
      const input = document.getElementById("chatInput");
      if (input) input.setAttribute("maxlength", String(maxLength));
      updateCharCounter();
    }
  });

  window.addEventListener("tnstc:languagechange", () => {
    renderSuggestedChips();
    renderAllMessages();
  });

  document.addEventListener("DOMContentLoaded", initChat);
})();
