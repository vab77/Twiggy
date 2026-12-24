"use strict";

const $ = (selector, scope = document) => scope.querySelector(selector);
const iconPaths = {
  sparkles:
    "M11 3l1.8 5.2L18 10l-5.2 1.8L11 17l-1.8-5.2L4 10l5.2-1.8L11 3z M19 15l1 2.5 2.5 1L20 19.6l-1 2.4-1-2.4-2.5-1.1 2.5-1 1-2.5z",
  receipt:
    "M5 3l2 1.5L9 3l3 1.5L15 3l2 1.5L19 3v18l-2-1.5-2 1.5-3-1.5L9 21l-2-1.5L5 21z M8.5 8h7 M8.5 12h7 M8.5 16H12",
  pin: "M19 10c0 5-7 11-7 11S5 15 5 10a7 7 0 1114 0z M14.5 10a2.5 2.5 0 11-5 0 2.5 2.5 0 015 0",
  "chevron-down": "m6 9 6 6 6-6",
  "chevron-right": "m9 5 7 7-7 7",
  user: "M16 8a4 4 0 11-8 0 4 4 0 018 0 M4.5 20c.6-4.1 3-6 7.5-6s6.9 1.9 7.5 6",
  "new-chat":
    "M13 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-7 M16 4l4 4 M10 14l1-4 7-7a1.4 1.4 0 012 0l1 1a1.4 1.4 0 010 2l-7 7-4 1z",
  leaf: "M19.5 3c-1 2-3.5 3-7 3-5.5 0-9 3.5-9 7.6 0 3.5 2.4 6 6 6C16.1 19.6 21 13.2 19.5 3z M4 21c2-5 5-9 11-12",
  chilli:
    "M16 8c2 1 3.5 2.1 3.5 5 0 4-3 6.8-7.5 7.4-3.6.6-6.8-.5-9-2.8 5.1.4 9.5-2.2 10.2-6.6.3-1.8 1.1-2.8 2.8-3z M16 8c-.8-2.8.5-4.5 3-5 M13.5 10l3.1 1.5 2.2-.2",
  timer:
    "M15 3H9 M12 3v3 M19 8l1.5-1.5 M20 14a8 8 0 11-16 0 8 8 0 0116 0 M12 10v4l2.5 1.2",
  "arrow-up-right": "M6 18 18 6 M7 6h11v11",
  "arrow-up": "M12 19V5 M5.8 11.4 12 5l6.2 6.4",
  "shield-check":
    "M12 2l8 3v6c0 4.6-3.2 8.2-8 11-4.8-2.8-8-6.4-8-11V5l8-3z M8.5 11.5l2.4 2.5 4.7-5",
  mic: "M15 6a3 3 0 10-6 0v6a3 3 0 106 0V6z M5 11.5a7 7 0 0014 0 M12 19v3 M9 22h6",
  bag: "M5 7h14l1.5 14h-17L5 7z M8.5 9V6a3.5 3.5 0 017 0v3",
  sliders:
    "M3 6h5 M12 6h9 M10 3v6 M3 12h11 M18 12h3 M16 9v6 M3 18h3 M10 18h11 M8 15v6",
  x: "M6 6l12 12 M6 18 18 6",
  volume: "M4 10h4l5-4v12l-5-4H4v-4z M16 8a6 6 0 010 8 M18 5a10 10 0 010 14",
  users: "M16 21v-2a4 4 0 00-4-4H7a4 4 0 00-4 4v2 M9.5 11a4 4 0 110-8 4 4 0 010 8z M20 21v-2a4 4 0 00-3-3.87 M16 3.13a4 4 0 010 7.75",
  copy: "M8 8V4a2 2 0 012-2h10a2 2 0 012 2v12a2 2 0 01-2 2h-4 M4 8h10a2 2 0 012 2v10a2 2 0 01-2 2H4a2 2 0 01-2-2V10a2 2 0 012-2z",
};
function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "icon");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", iconPaths[name]);
  svg.append(path);
  return svg;
}
document
  .querySelectorAll("[data-icon]")
  .forEach((el) => el.replaceWith(icon(el.dataset.icon)));
function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}
function action(label, cls, handler) {
  const node = el("button", cls, label);
  node.type = "button";
  node.addEventListener("click", handler);
  return node;
}
const money = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  maximumFractionDigits: 0,
});
const currency = (value) => money.format(Number(value) || 0);
const defaultProfile = {
  diet: "nonveg",
  allergens: [],
  city: "Bengaluru",
  budget: 500,
  address: "",
};
const allergenNames = {
  dairy: "Dairy",
  egg: "Egg",
  gluten: "Gluten",
  peanut: "Peanut",
  shellfish: "Shellfish",
  soy: "Soy",
  tree_nut: "Tree nut",
};
const dietNames = {
  nonveg: "All diets",
  veg: "Vegetarian",
  jain: "Jain",
  eggetarian: "Eggetarian",
};
const tokenKey = "twiggy.session",
  emailKey = "twiggy.email",
  groupKey = "twiggy.group",
  inviteKey = "twiggy.group-invite";
let token = sessionStorage.getItem(tokenKey) || "";
let groupId = sessionStorage.getItem(groupKey) || "";
let activeGroup = null;
let conversation = 0;
let seenRevision = "";
// Abort reads and streams from the previous identity before updating the UI.
let sessionLifetime = new AbortController();
let profile = { ...defaultProfile },
  cart = { items: [], total: 0 };
let guestRequest = null,
  busy = false,
  mutating = false,
  authMode = "login",
  toastTimer;
let tracked = new Map(),
  orderData = [],
  activeChat = null;
let hasProfile = false;
function toast(message) {
  clearTimeout(toastTimer);
  $("#toast").textContent = message;
  $("#toast").hidden = false;
  toastTimer = setTimeout(() => {
    $("#toast").hidden = true;
  }, 4800);
}
function showRequestError(error) {
  if (error.name !== "AbortError") toast(error.message);
}
function errorMessage(data, status) {
  const detail = data?.detail ?? data?.error ?? data?.message;
  if (typeof detail === "string") return detail;
  if (typeof detail?.message === "string") return detail.message;
  if (Array.isArray(detail))
    return detail.map((x) => x.msg || "Check the form fields.").join(" ");
  return status === 429
    ? "Too many requests. Try again in a moment."
    : `The request could not be completed (HTTP ${status}). Please try again.`;
}
async function request(
  path,
  { method = "GET", body, auth = true, stream = false, signal } = {},
) {
  const lifetime = sessionLifetime.signal;
  const requestSignal = signal ? AbortSignal.any([signal, lifetime]) : lifetime;
  const headers = { Accept: stream ? "text/event-stream" : "application/json" };
  if (auth) {
    headers.Authorization = "Bearer " + (await ensureSession());
    if (groupId) headers["X-Group-ID"] = groupId;
  }
  lifetime.throwIfAborted();
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: requestSignal,
      cache: "no-store",
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw Error("Could not reach Twiggy. Check your connection and try again.");
  }
  lifetime.throwIfAborted();
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    lifetime.throwIfAborted();
    if (response.status === 401 && auth) {
      resetSession();
      toast("Your session expired. Sign in again or continue as a guest.");
      throw new DOMException("The session expired.", "AbortError");
    }
    const error = Error(errorMessage(data, response.status));
    error.code = data?.code;
    throw error;
  }
  if (stream) return response;
  const result = response.status === 204 ? {} : await response.json();
  lifetime.throwIfAborted();
  return result;
}
function setToken(value) {
  if (!value || typeof value !== "string")
    throw Error("Twiggy did not return a session. Please try again.");
  token = value;
  sessionStorage.setItem(tokenKey, value);
}
async function ensureSession() {
  if (token) return token;
  if (!guestRequest) {
    const lifetime = sessionLifetime.signal;
    guestRequest = request("/api/eval/token", {
      method: "POST",
      auth: false,
      body: {
        diet: profile.diet,
        allergens: profile.allergens,
        city: profile.city,
        budget: profile.budget,
      },
    })
      .then((data) => {
        lifetime.throwIfAborted();
        setToken(data.token);
        return token;
      })
      .finally(() => {
        if (!lifetime.aborted) guestRequest = null;
      });
  }
  return guestRequest;
}
function resetChat() {
  activeChat?.abort();
  conversation++;
  seenRevision = "";
  $("#messages").replaceChildren();
  $("#welcome").hidden = false;
  $("#message").value = "";
}
function resetSession() {
  sessionLifetime.abort();
  sessionLifetime = new AbortController();
  guestRequest = null;
  window.speechSynthesis?.cancel();
  for (const dialog of document.querySelectorAll("dialog")) {
    if (dialog.open) dialog.close();
    dialog.querySelector("form")?.reset();
  }
  for (const controller of tracked.values()) controller.abort();
  tracked.clear();
  orderData = [];
  resetChat();
  token = "";
  sessionStorage.removeItem(tokenKey);
  sessionStorage.removeItem(emailKey);
  sessionStorage.removeItem(groupKey);
  sessionStorage.removeItem(inviteKey);
  groupId = "";
  activeGroup = null;
  profile = { ...defaultProfile };
  cart = { items: [], total: 0 };
  hasProfile = false;
  renderProfile();
  renderGroup();
  renderCart();
  renderOrders();
}
function renderProfile() {
  $("#city-label").textContent = profile.city;
  $("#prefs-summary").textContent = hasProfile
    ? `${dietNames[profile.diet] || profile.diet} · ${currency(profile.budget)} budget`
    : "Diet, allergens & budget";
  $("#account-button").title = profile.email || "Account and sign in";
}
function renderGroup() {
  const status = $("#group-status"),
    button = $("#group-button"),
    link = sessionStorage.getItem(inviteKey) || "";
  status.hidden = !groupId;
  status.textContent = activeGroup
    ? `${activeGroup.member_count} people · ${activeGroup.is_owner ? "You place the order" : "Host places the order"}`
    : groupId ? "Loading shared cart…" : "";
  $("span", button).textContent = groupId ? "Manage group order" : "Start a group order";
  $("#group-current").hidden = !groupId;
  $("#group-start").hidden = !!groupId;
  $("#group-description").textContent = activeGroup
    ? `Shared cart for ${activeGroup.city}. ${activeGroup.member_count} members.`
    : "Loading group details…";
  $("#group-link").value = link;
  $("#copy-group-link").disabled = !link;
  $("#end-group").hidden = !activeGroup?.is_owner;
  $("#leave-group").hidden = !!activeGroup?.is_owner;
}
async function refreshGroup() {
  if (!groupId) {
    activeGroup = null;
    renderGroup();
    return;
  }
  try {
    activeGroup = await request("/api/groups/" + encodeURIComponent(groupId));
    renderGroup();
  } catch (error) {
    if (error.code === "group_not_found") {
      sessionStorage.removeItem(groupKey);
      sessionStorage.removeItem(inviteKey);
      groupId = "";
      activeGroup = null;
      renderGroup();
      await refreshCart();
      toast("This group order has expired or ended.");
      return;
    }
    throw error;
  }
}
async function loadContextSuggestions() {
  const section = $("#context-suggestions"),
    list = $("#context-list");
  try {
    const data = await request("/api/suggestions");
    list.replaceChildren();
    for (const suggestion of data.suggestions) {
      const button = el("button", "context-item"),
        label = el("span", "", suggestion.dish),
        detail = el("small", "", `${suggestion.restaurant} · ${currency(suggestion.price)}`);
      button.type = "button";
      button.append(label, detail);
      button.addEventListener("click", () => sendMessage(suggestion.prompt));
      list.append(button);
    }
    $("#context-title").textContent = `${data.period} ideas`;
    $("#context-condition").textContent = data.weather
      ? `${data.weather.condition} · ${data.weather.temperature}°C`
      : "Weather unavailable";
    section.hidden = !data.suggestions.length;
  } catch {
    section.hidden = true;
  }
}
function inviteFromUrl(value) {
  const url = new URL(value, location.href),
    params = new URLSearchParams(url.hash.slice(1));
  if (url.origin !== location.origin || !params.get("invite"))
    throw Error("Paste a Twiggy group invite link.");
  return params.get("invite");
}
async function joinGroupInvite(invite, link = location.href) {
  const result = await request("/api/groups/join", {
    method: "POST",
    body: { invite_token: invite },
  });
  groupId = result.group_id;
  activeGroup = null;
  sessionStorage.setItem(groupKey, groupId);
  sessionStorage.setItem(inviteKey, link);
  history.replaceState(null, "", location.pathname + location.search + "#kitchen");
  await Promise.all([refreshGroup(), refreshCart()]);
  $("#group-dialog").close();
  toast("Joined the group order.");
}
async function refreshProfile() {
  profile = {
    ...defaultProfile,
    email: sessionStorage.getItem(emailKey),
    ...(await request("/api/me")),
  };
  hasProfile = true;
  renderProfile();
}
function renderCart() {
  const items = cart.items || [],
    count = items.reduce((sum, x) => sum + Number(x.quantity || 0), 0);
  $("#bag-count").textContent = count + " " + (count === 1 ? "item" : "items");
  const body = $("#cart-content");
  body.replaceChildren();
  if (!items.length) {
    const empty = el("div", "empty-cart");
    const sign = el("span", "empty-sign");
    sign.append(icon("bag"));
    empty.append(
      sign,
      el("strong", "", "Your cart is empty"),
      el("p", "", "Dishes you add with Genie will appear here."),
    );
    body.append(empty);
  } else {
    if (cart.restaurant_name)
      body.append(el("div", "cart-restaurant", cart.restaurant_name));
    const list = el("div", "cart-items");
    for (const item of items) {
      const line = el("div", "cart-line"),
        copy = el("div"),
        stepper = el("div", "stepper");
      const price = item.price ?? item.unit_price;
      copy.append(
        el("strong", "", item.name || item.dish_name),
        el("small", "", currency(price) + " each"),
      );
      for (const [label, amt] of [
        ["−", -1],
        ["+", 1],
      ]) {
        const change = action(label, "", () => updateItem(item, amt));
        change.setAttribute(
          "aria-label",
          (amt < 0 ? "Decrease " : "Increase ") + (item.name || item.dish_name),
        );
        change.disabled = busy || mutating;
        if (amt > 0) stepper.append(el("span", "", item.quantity));
        stepper.append(change);
      }
      line.append(copy, stepper);
      list.append(line);
    }
    body.append(list);
  }
  const total = el("div", "cart-total");
  total.append(
    el("span", "", "Subtotal"),
    el("strong", "", currency(cart.total)),
  );
  body.append(total);
  if (items.length) {
    const footer = el("div", "cart-footer");
    const review = action("Review order", "primary full-width", () =>
      sendMessage("Preview my cart"),
    );
    review.disabled = busy || mutating;
    footer.append(review);
    body.append(footer);
  }
}
async function refreshCart() {
  cart = await request("/api/cart");
  renderCart();
}
async function updateItem(item, amt) {
  if (mutating || busy) return;
  mutating = true;
  renderCart();
  try {
    await request("/api/cart/items/" + encodeURIComponent(item.dish_id), {
      method: "PATCH",
      body: { quantity: item.quantity + amt },
    });
    $("#messages .chat-actions")?.remove();
    await refreshCart();
  } catch (error) {
    showRequestError(error);
  } finally {
    mutating = false;
    renderCart();
  }
}

// Parse standard SSE framing, including CRLF, multi-line data and comments.
async function consumeEvents(response, onEvent) {
  if (!response.body)
    throw Error("Your browser could not open the live stream.");
  const reader = response.body.getReader(),
    decoder = new TextDecoder();
  let buffer = "",
    data = [];
  function line(value) {
    if (value.endsWith("\r")) value = value.slice(0, -1);
    if (!value) {
      if (data.length) onEvent(JSON.parse(data.join("\n")));
      data = [];
      return;
    }
    if (value.startsWith("data:")) data.push(value.slice(5).replace(/^ /, ""));
  }
  try {
    for (;;) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      let end;
      while ((end = buffer.indexOf("\n")) !== -1) {
        line(buffer.slice(0, end));
        buffer = buffer.slice(end + 1);
      }
      if (done) {
        if (buffer) line(buffer);
        line("");
        break;
      }
    }
  } finally {
    reader.releaseLock();
  }
}
function scrollChat() {
  const node = $("#chat-scroll");
  node.scrollTop = node.scrollHeight;
}
function appendMessage(role, text) {
  $("#welcome").hidden = true;
  const row = el("div", "message " + role),
    content = el("div", "message-content");
  const label = el(
    "div",
    "message-label",
    role === "user" ? "You" : "Twiggy Genie",
  );
  const body = el("div", "message-body", text);
  content.append(label, body);
  row.append(content);
  $("#messages").append(row);
  scrollChat();
  return { row, label, content, body };
}
const toolLabels = {
  search_restaurants: "Finding restaurants",
  get_menu: "Checking the menu",
  add_to_cart: "Adding to your cart",
  set_cart_item: "Changing the quantity",
  swap_cart_item: "Replacing a dish",
  list_orders: "Checking your order history",
  view_cart: "Reading your cart",
  preview_order: "Preparing your preview",
  place_order: "Placing your order",
  track_order: "Tracking your order",
  cancel_order: "Cancelling your order",
};
function showTrace(msg, event) {
  if (!msg.traces) {
    msg.traces = el("details", "traces");
    msg.traces.append(el("summary", "", "Tool activity"));
    msg.content.insertBefore(msg.traces, msg.body);
  }
  const label = toolLabels[event.name] || event.name || "Running tool";
  if (event.status === "start" || !msg.pending) {
    msg.pending = el("div", "trace-row", label + "…");
    msg.traces.append(msg.pending);
  }
  if (event.status !== "start") {
    msg.pending.textContent =
      label + (event.summary ? " · " + event.summary : " · Complete");
    msg.pending = null;
  }
}
function addPlayback(msg) {
  if (!("speechSynthesis" in window) || !msg.body.textContent) return;
  const read = action("", "read-button", () => {
    window.speechSynthesis.cancel();
    const language = $("#voice-language").value;
    const speech = new SpeechSynthesisUtterance(
      language === "hi-IN" ? hinglishSpeech(msg.body.textContent) : msg.body.textContent,
    );
    speech.lang = language;
    window.speechSynthesis.speak(speech);
  });
  read.append(icon("volume"));
  read.title = "Read reply aloud";
  read.setAttribute("aria-label", read.title);
  msg.label.append(read);
}
function hinglishSpeech(text) {
  let match = text.match(/^(.+ from .+)\. Total ₹([\d,]+) · estimated delivery (\d+) minutes\. Shall I place this order\?(.*)$/s);
  if (match)
    return `${match[1]}. Total ₹${match[2]} hai. Delivery ${match[3]} minute mein. Order place kar doon?${match[4]}`;
  match = text.match(/^Please confirm once more\. Place this ₹([\d,]+) order\?$/);
  if (match) return `Ek baar aur confirm kar dijiye. ₹${match[1]} ka order place kar doon?`;
  match = text.match(/^(.+) from (.+) fits\. Add (\d+) to your cart\?$/);
  if (match) return `${match[1]}, ${match[2]} se, aapke liye sahi hai. ${match[3]} cart mein add kar doon?`;
  match = text.match(/^Order (\S+) is placed\. Estimated delivery in (\d+) minutes\.$/);
  if (match) return `Order ${match[1]} place ho gaya. Delivery lagbhag ${match[2]} minute mein.`;
  match = text.match(/^Cancel order (\S+) for ₹([\d,]+)\?$/);
  if (match) return `₹${match[2]} wala order ${match[1]} cancel kar doon?`;
  match = text.match(/^Order (\S+) is cancelled\.$/);
  if (match) return `Order ${match[1]} cancel ho gaya.`;
  if (text === "Your cart is empty. What would you like to eat?")
    return "Aapka cart khaali hai. Kya khana pasand karenge?";
  if (text === "Your cart is empty. Which dish did you mean?")
    return "Aapka cart khaali hai. Kaunsi dish chahiye thi?";
  if (text === "What dish, cuisine or spice level are you in the mood for?")
    return "Kis dish, cuisine ya spice level ka mood hai?";
  if (text === "What would you like to order?") return "Kya order karna chahenge?";
  return text;
}
function setBusy(value) {
  busy = value;
  $("#send").disabled = value;
  $("#new-chat").disabled = value;
  $("#account-button").disabled = value;
  $("#profile-button").disabled = value;
  $("#location-button").disabled = value;
  renderCart();
}
async function sendMessage(input, revision = seenRevision) {
  const text = input.trim();
  if (!text || busy || mutating) return;
  if (location.hash === "#orders") location.hash = "kitchen";
  $("#message").value = "";
  $("#message").style.height = "";
  setBusy(true);
  const lifetime = sessionLifetime.signal;
  conversation++;
  $("#messages .chat-actions")?.remove();
  appendMessage("user", text);
  const msg = appendMessage("assistant", "Finding your meal…");
  let answer = "",
    finished = false;
  const controller = new AbortController();
  activeChat = controller;
  try {
    const res = await request("/api/chat", {
      method: "POST",
      body: { message: text, seen_revision: revision },
      stream: true,
      signal: controller.signal,
    });
    await consumeEvents(res, (event) => {
      lifetime.throwIfAborted();
      if (event.type === "tool") showTrace(msg, event);
      if (event.type === "delta") {
        answer += event.text;
        msg.body.textContent = answer;
      }
      if (event.type === "error")
        throw Error(event.message || "Genie could not complete the request.");
      if (event.type === "done") {
        if (typeof event.revision !== "string")
          throw Error(
            "Could not verify the chat revision. Reload the conversation before confirming.",
          );
        const promptRevision = event.revision;
        seenRevision = promptRevision;
        finished = true;
        if (event.cart) {
          cart = event.cart;
          renderCart();
        }
        const prompts = {
          recommend: "Add to cart",
          preview: "Confirm order",
          high_value: "Confirm total again",
          confirm_cancel: "Confirm cancellation",
          account_required: "Create account to continue",
        };
        if (prompts[event.outcome]) {
          const actions = el("div", "chat-actions");
          actions.append(
            action(prompts[event.outcome], "small-btn", () => {
              if (event.outcome === "account_required") {
                $("#account-button").click();
                showAuth("signup");
              } else sendMessage("yes", promptRevision);
            }),
            action("No thanks", "small-btn", () =>
              sendMessage("no", promptRevision),
            ),
          );
          msg.content.append(actions);
        }
        if (event.order) trackOrder(event.order, true);
        if (!answer && event.text) {
          answer = event.text;
          msg.body.textContent = answer;
        }
      }
      scrollChat();
    });
    if (!finished)
      throw Error(
        "The reply was interrupted. Check your cart or orders before trying again.",
      );
    if (!answer) msg.body.textContent = "Done. Your cart is up to date.";
    addPlayback(msg);
    await refreshCart();
    if (!hasProfile) await refreshProfile();
  } catch (error) {
    if (error.code === "stale_conversation") {
      seenRevision = "";
      try {
        await Promise.all([loadHistory(), refreshCart()]);
        toast(
          "This chat changed in another tab. Review the latest conversation and cart before replying.",
        );
      } catch (reloadError) {
        if (reloadError.name !== "AbortError")
          toast(
            "The conversation changed. Reload the page to review your cart and latest messages.",
          );
      }
    } else if (error.name !== "AbortError") {
      msg.body.textContent = (answer ? answer + "\n\n" : "") + error.message;
      if (token) await refreshCart().catch(() => {});
    }
  } finally {
    if (activeChat === controller) activeChat = null;
    setBusy(false);
    scrollChat();
  }
}

$("#chat-form").addEventListener("submit", (e) => {
  e.preventDefault();
  sendMessage($("#message").value);
});
$("#message").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    sendMessage(e.target.value);
  }
});
$("#message").addEventListener("input", (e) => {
  e.target.style.height = "auto";
  e.target.style.height = Math.min(e.target.scrollHeight, 100) + "px";
});
document
  .querySelectorAll("[data-prompt]")
  .forEach((btn) =>
    btn.addEventListener("click", () => sendMessage(btn.dataset.prompt)),
  );
$("#new-chat").addEventListener("click", async () => {
  if (busy) return;
  setBusy(true);
  try {
    if (token) await request("/api/chat", { method: "DELETE" });
    resetChat();
    $("#message").focus();
  } catch (error) {
    showRequestError(error);
  } finally {
    setBusy(false);
  }
});

function showProfile() {
  const form = $("#profile-form");
  for (const key of ["city", "diet", "budget", "address", "lat", "lng"])
    form.elements[key].value = profile[key] ?? "";
  for (const input of form.querySelectorAll("[name=allergen]"))
    input.checked = (profile.allergens || []).includes(input.value);
  $("#profile-error").textContent = "";
  $("#profile-dialog").showModal();
}
for (const [value, label] of Object.entries(allergenNames)) {
  const wrap = el("label"),
    input = el("input");
  input.type = "checkbox";
  input.name = "allergen";
  input.value = value;
  wrap.append(input, document.createTextNode(label));
  $("#allergens").append(wrap);
}
$("#profile-form").elements.city.addEventListener("change", () => {
  const fields = $("#profile-form").elements;
  fields.lat.value = "";
  fields.lng.value = "";
});
$("#profile-button").addEventListener("click", showProfile);
$("#location-button").addEventListener("click", showProfile);
$("#profile-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = new FormData(e.target),
    btn = $("button[type=submit]", e.target);
  btn.disabled = true;
  const body = {
    city: data.get("city"),
    address: data.get("address").trim(),
    diet: data.get("diet"),
    allergens: data.getAll("allergen"),
    budget: Number(data.get("budget")),
  };
  try {
    const lat = data.get("lat"),
      lng = data.get("lng");
    if (Boolean(lat) !== Boolean(lng))
      throw Error(
        "Enter both latitude and longitude, or clear both to use the city centre.",
      );
    body.lat = lat ? Number(lat) : null;
    body.lng = lng ? Number(lng) : null;
    await request("/api/me", { method: "PATCH", body });
    await Promise.all([refreshProfile(), refreshCart()]);
    $("#messages .chat-actions")?.remove();
    $("#profile-dialog").close();
    toast("Food preferences saved.");
  } catch (error) {
    if (error.name !== "AbortError")
      $("#profile-error").textContent = error.message;
  } finally {
    btn.disabled = false;
  }
});
document
  .querySelectorAll(".close-dialog")
  .forEach((btn) =>
    btn.addEventListener("click", () => btn.closest("dialog").close()),
  );
document.querySelectorAll("dialog").forEach((dlg) =>
  dlg.addEventListener("click", (e) => {
    if (e.target !== dlg) return;
    const r = dlg.getBoundingClientRect();
    if (
      e.clientX < r.left ||
      e.clientX > r.right ||
      e.clientY < r.top ||
      e.clientY > r.bottom
    )
      dlg.close();
  }),
);

function showAuth(mode) {
  authMode = mode;
  const signup = mode === "signup";
  $("#tab-login").classList.toggle("selected", !signup);
  $("#tab-signup").classList.toggle("selected", signup);
  $("#auth-submit").textContent = signup ? "Create account" : "Sign in";
  $("#auth-error").textContent = "";
  $("#auth-note").textContent = signup
    ? "Create a new kitchen with your current food preferences."
    : "Sign in to access your orders and saved preferences.";
  const password = $("#auth-form").elements.password;
  password.autocomplete = signup ? "new-password" : "current-password";
  password.minLength = signup ? 10 : 1;
}
$("#tab-login").addEventListener("click", () => showAuth("login"));
$("#tab-signup").addEventListener("click", () => showAuth("signup"));
$("#account-button").addEventListener("click", () => {
  $("#auth-content").hidden = !!profile.email;
  $("#signed-in").hidden = !profile.email;
  $("#account-title").textContent = profile.email
    ? "Your account"
    : "Welcome to Twiggy";
  $("#email-label").textContent = profile.email || "";
  $("#auth-form").reset();
  showAuth("login");
  $("#account-dialog").showModal();
});
$("#auth-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target,
    body = {
      email: form.elements.email.value.trim(),
      password: form.elements.password.value,
    };
  if (authMode === "signup")
    body.profile = {
      city: profile.city,
      diet: profile.diet,
      budget: profile.budget,
      allergens: profile.allergens,
      address: profile.address,
      lat: profile.lat ?? null,
      lng: profile.lng ?? null,
    };
  $("#auth-submit").disabled = true;
  try {
    const result = await request("/api/auth/" + authMode, {
      method: "POST",
      body,
      auth: authMode === "signup" && !!token && !profile.email,
    });
    resetSession();
    setToken(result.token);
    sessionStorage.setItem(emailKey, body.email);
    form.reset();
    $("#account-dialog").close();
    await loadSession();
    toast(authMode === "signup" ? "Your account is ready." : "Signed in.");
  } catch (error) {
    if (error.name !== "AbortError") {
      if ($("#account-dialog").open)
        $("#auth-error").textContent = error.message;
      else toast(error.message);
    }
  } finally {
    $("#auth-submit").disabled = false;
  }
});
$("#group-button").addEventListener("click", async () => {
  $("#group-error").textContent = "";
  try {
    await refreshGroup();
    $("#group-dialog").showModal();
  } catch (error) {
    showRequestError(error);
  }
});
$("#context-refresh").addEventListener("click", loadContextSuggestions);
$("#create-group").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const result = await request("/api/groups", { method: "POST" });
    groupId = result.group_id;
    const url = new URL(location.href);
    url.hash = `group=${encodeURIComponent(groupId)}&invite=${encodeURIComponent(result.invite_token)}`;
    sessionStorage.setItem(groupKey, groupId);
    sessionStorage.setItem(inviteKey, url.href);
    await Promise.all([refreshGroup(), refreshCart()]);
    toast("Group order started. Share the invite link with friends.");
  } catch (error) {
    $("#group-error").textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
$("#join-group-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = event.currentTarget.elements.invite;
  try {
    await joinGroupInvite(inviteFromUrl(input.value.trim()), input.value.trim());
  } catch (error) {
    $("#group-error").textContent = error.message;
  }
});
$("#copy-group-link").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("#group-link").value);
    toast("Group invite link copied.");
  } catch {
    $("#group-link").select();
    toast("Select and copy the invite link.");
  }
});
$("#leave-group").addEventListener("click", async () => {
  if (!groupId) return;
  try {
    await request(`/api/groups/${encodeURIComponent(groupId)}/membership`, { method: "DELETE" });
    sessionStorage.removeItem(groupKey);
    sessionStorage.removeItem(inviteKey);
    groupId = "";
    activeGroup = null;
    await Promise.all([refreshGroup(), refreshCart()]);
    $("#group-dialog").close();
    toast("Left the group order.");
  } catch (error) {
    $("#group-error").textContent = error.message;
  }
});
$("#end-group").addEventListener("click", async () => {
  if (!groupId) return;
  try {
    await request(`/api/groups/${encodeURIComponent(groupId)}`, { method: "DELETE" });
    sessionStorage.removeItem(groupKey);
    sessionStorage.removeItem(inviteKey);
    groupId = "";
    activeGroup = null;
    await Promise.all([refreshGroup(), refreshCart()]);
    $("#group-dialog").close();
    toast("Group order ended.");
  } catch (error) {
    $("#group-error").textContent = error.message;
  }
});
$("#logout").addEventListener("click", async () => {
  const btn = $("#logout");
  btn.disabled = true;
  try {
    await request("/api/auth/logout", { method: "POST" });
    resetSession();
    $("#account-dialog").close();
    toast("Signed out.");
  } catch (error) {
    showRequestError(error);
  } finally {
    btn.disabled = false;
  }
});

function orderId(order) {
  return order.order_id || order.id;
}
function prettyStatus(status) {
  return String(status || "Placed")
    .toLowerCase()
    .split("_")
    .map((x) => x.charAt(0).toUpperCase() + x.slice(1))
    .join(" ");
}
function doneStatus(status) {
  return ["DELIVERED", "CANCELLED", "CANCELED"].includes(
    String(status).toUpperCase(),
  );
}
function renderOrders() {
  const list = $("#order-list");
  list.replaceChildren();
  if (!orderData.length) {
    const box = el("div", "panel empty-orders"),
      sign = el("span", "empty-sign");
    sign.append(icon("receipt"));
    box.append(
      sign,
      el("strong", "", "No orders yet"),
      el(
        "p",
        "",
        "Your confirmed orders and delivery updates will appear here.",
      ),
    );
    list.append(box);
    return;
  }
  for (const order of orderData) {
    const box = el("article", "panel order-card"),
      top = el("div", "order-top");
    top.append(
      el("h2", "", order.restaurant_name || "Twiggy order"),
      el("span", "status", prettyStatus(order.status)),
    );
    box.append(top);
    const lines = (order.items || []).map(
      (x) => (x.quantity || 1) + " × " + (x.name || x.dish_name || x.dish_id),
    );
    if (lines.length) box.append(el("p", "muted", lines.join(" · ")));
    box.append(
      el("p", "muted", currency(order.total) + " · Order " + orderId(order)),
    );
    list.append(box);
  }
}
function upsertOrder(order) {
  const i = orderData.findIndex((x) => orderId(x) === orderId(order));
  if (i < 0) orderData.unshift(order);
  else orderData[i] = { ...orderData[i], ...order };
  renderOrders();
}
function announceStatus(order) {
  const id = String(orderId(order)),
    prior = [...$("#messages").querySelectorAll("[data-order]")].find(
      (node) => node.dataset.order === id,
    );
  const node = prior || el("div", "live-order");
  node.textContent =
    (order.restaurant_name || "Your order") +
    " · " +
    prettyStatus(order.status);
  node.dataset.order = id;
  if (!prior) {
    $("#welcome").hidden = true;
    $("#messages").append(node);
  }
  scrollChat();
}
async function trackOrder(order, announce) {
  const id = orderId(order);
  if (!id) return;
  upsertOrder(order);
  if (announce) announceStatus(order);
  if (doneStatus(order.status) || tracked.has(id)) return;
  const controller = new AbortController();
  const lifetime = sessionLifetime.signal;
  tracked.set(id, controller);
  try {
    const res = await request(
      "/api/orders/" + encodeURIComponent(id) + "/events",
      { stream: true, signal: controller.signal },
    );
    await consumeEvents(res, (event) => {
      lifetime.throwIfAborted();
      const update = event.order || event;
      if (!update.status) return;
      const changed = order.status !== update.status;
      order = { ...order, ...update };
      upsertOrder(order);
      if (announce || changed) announceStatus(order);
      if (doneStatus(order.status)) controller.abort();
    });
  } catch (error) {
    if (error.name !== "AbortError" && token)
      toast("Live tracking paused. Open My orders to refresh.");
  } finally {
    if (tracked.get(id) === controller) tracked.delete(id);
  }
}
async function loadOrders() {
  if (!token) {
    renderOrders();
    return;
  }
  const data = await request("/api/orders");
  orderData = data.orders || [];
  renderOrders();
  for (const order of orderData)
    if (!doneStatus(order.status)) trackOrder(order, false);
}
async function loadHistory() {
  const current = conversation;
  const data = await request("/api/chat");
  if (current !== conversation) return;
  if (typeof data.revision !== "string")
    throw Error("Reload to get the latest chat revision.");
  $("#messages").replaceChildren();
  $("#welcome").hidden = false;
  for (const entry of data.messages || []) {
    if (!["assistant", "user"].includes(entry.role)) continue;
    const msg = appendMessage(entry.role, entry.text);
    if (entry.role === "assistant") addPlayback(msg);
  }
  seenRevision = data.revision;
}
async function loadSession() {
  const lifetime = sessionLifetime.signal;
  await Promise.all([
    refreshProfile(),
    refreshCart(),
    loadOrders(),
    loadHistory(),
    refreshGroup(),
    loadContextSuggestions(),
  ]);
  lifetime.throwIfAborted();
}
function nav() {
  const viewing = location.hash === "#orders";
  $("#orders").hidden = !viewing;
  $("#kitchen").hidden = viewing;
  for (const [id, active] of [
    ["nav-orders", viewing],
    ["nav-kitchen", !viewing],
  ]) {
    const link = document.getElementById(id);
    link.classList.toggle("active", active);
    if (active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (viewing) loadOrders().catch(showRequestError);
}
window.addEventListener("hashchange", nav);
const SpeechRecognition =
  window.SpeechRecognition || window.webkitSpeechRecognition;
if (SpeechRecognition) {
  const recognition = new SpeechRecognition(),
    btn = $("#voice"),
    language = $("#voice-language");
  let listening = false;
  language.value = sessionStorage.getItem("twiggy.voice-language") || "en-IN";
  recognition.lang = language.value;
  language.addEventListener("change", () => {
    recognition.lang = language.value;
    sessionStorage.setItem("twiggy.voice-language", language.value);
  });
  recognition.interimResults = false;
  recognition.continuous = false;
  btn.hidden = false;
  btn.setAttribute("aria-pressed", "false");
  recognition.onstart = () => {
    listening = true;
    btn.setAttribute("aria-pressed", "true");
    btn.title = "Stop recording";
    toast("Listening…");
  };
  recognition.onend = () => {
    listening = false;
    btn.setAttribute("aria-pressed", "false");
    btn.title = "Dictate a message";
  };
  recognition.onresult = (e) => {
    const input = $("#message");
    input.value = (input.value + " " + e.results[0][0].transcript)
      .trim()
      .slice(0, input.maxLength);
    input.dispatchEvent(new Event("input"));
    input.focus();
    toast("Review your message, then send.");
  };
  recognition.onerror = (e) => {
    if (e.error !== "aborted")
      toast(
        e.error === "not-allowed"
          ? "Allow microphone access to dictate a message."
          : "Voice input is unavailable. Type your message instead.",
      );
  };
  btn.addEventListener("click", () => {
    try {
      if (listening) recognition.stop();
      else recognition.start();
    } catch {
      toast("Voice input is busy. Try again.");
    }
  });
}
renderCart();
renderGroup();
renderProfile();
renderOrders();
nav();
const inviteParams = new URLSearchParams(location.hash.slice(1));
if (inviteParams.get("invite"))
  joinGroupInvite(inviteParams.get("invite"), location.href).catch(showRequestError);
else if (token) loadSession().catch(showRequestError);
else loadContextSuggestions();
