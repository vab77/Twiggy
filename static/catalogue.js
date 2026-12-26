"use strict";

const cuisineArt = new Map([
  ["Biryani", "biryani"],
  ["South Indian", "south-indian"],
  ["North Indian", "north-indian"],
  ["Chinese", "chinese"],
  ["Street Food", "street-food"],
  ["Healthy", "healthy"],
  ["Seafood", "seafood"],
  ["Desserts", "desserts"],
]);

let selectedCuisine = "";
let catalogueRestaurants = null;
let catalogueKey = "";
let catalogueController;
let catalogueSearchTimer;
let menuController;
let openMenu;

function cuisineCover(cuisine) {
  return "cuisine-cover cover-" + (cuisineArt.get(cuisine) || "biryani");
}

function selectCuisine(cuisine) {
  selectedCuisine = cuisine;
  $("#clear-cuisine").hidden = !cuisine;
  for (const button of $("#cuisine-list").children) {
    button.setAttribute("aria-pressed", String(button.dataset.cuisine === cuisine));
  }
  renderCatalogue();
}

function focusCatalogue() {
  $("#catalogue").scrollIntoView({ block: "start" });
  $("#restaurant-heading").focus({ preventScroll: true });
}

function resetCatalogue() {
  clearTimeout(catalogueSearchTimer);
  $("#catalogue-search").value = "";
  $("#browse-city").value = "delivery";
  $("#catalogue-sort").value = "rating";
  $("#catalogue-open").checked = false;
  selectCuisine("");
  loadCatalogue();
  focusCatalogue();
}

function initCatalogue() {
  for (const cuisine of cuisineArt.keys()) {
    const button = action("", "cuisine-tile", () => {
      selectCuisine(selectedCuisine === cuisine ? "" : cuisine);
      focusCatalogue();
    });
    button.dataset.cuisine = cuisine;
    button.setAttribute("aria-pressed", "false");
    button.append(el("span", cuisineCover(cuisine)), el("span", "cuisine-label", cuisine));
    $("#cuisine-list").append(button);
  }
  $("#clear-cuisine").addEventListener("click", () => {
    selectCuisine("");
    focusCatalogue();
  });
  $("#reset-catalogue").addEventListener("click", resetCatalogue);
  $("#catalogue-search-form").addEventListener("submit", (event) => {
    event.preventDefault();
    clearTimeout(catalogueSearchTimer);
    loadCatalogue();
    focusCatalogue();
  });
  $("#catalogue-search").addEventListener("input", () => {
    clearTimeout(catalogueSearchTimer);
    catalogueSearchTimer = setTimeout(loadCatalogue, 220);
  });
  $("#browse-city").addEventListener("change", loadCatalogue);
  $("#catalogue-sort").addEventListener("change", renderCatalogue);
  $("#catalogue-open").addEventListener("change", renderCatalogue);
  $("#menu-search").addEventListener("input", renderMenuItems);
  $("#menu-view-cart").addEventListener("click", () => $("#menu-dialog").close());
  $("#menu-dialog").addEventListener("close", () => {
    menuController?.abort();
    openMenu = null;
  });
}

function browseCity() {
  const city = $("#browse-city").value;
  return city === "delivery" ? profile.city : city;
}

async function loadCatalogue() {
  if ($("#explore").hidden) return;
  const city = browseCity();
  const query = $("#catalogue-search").value.trim();
  const key = JSON.stringify([city, query, profile.city, profile.lat, profile.lng]);
  if (catalogueKey === key) return;
  catalogueKey = key;
  catalogueController?.abort();
  const controller = new AbortController();
  catalogueController = controller;
  catalogueRestaurants = null;
  $("#catalogue-summary").textContent = "";
  $("#restaurant-list").replaceChildren();
  $("#catalogue-status").textContent = "Loading restaurants…";
  const params = new URLSearchParams();
  if (city) params.set("city", city);
  if (query) params.set("query", query);
  try {
    const data = await request("/api/catalogue/restaurants?" + params, { signal: controller.signal });
    controller.signal.throwIfAborted();
    catalogueRestaurants = data.restaurants;
    renderCatalogue();
  } catch (error) {
    if (controller.signal.aborted) return;
    catalogueKey = "";
    if (error.name === "AbortError") {
      loadCatalogue();
      return;
    }
    $("#catalogue-status").replaceChildren(
      el("p", "", "Could not load restaurants."),
      action("Try again", "small-btn", loadCatalogue),
    );
  }
}

function renderCatalogue() {
  if (!catalogueRestaurants) return;
  const openOnly = $("#catalogue-open").checked;
  const sort = $("#catalogue-sort").value;
  const restaurants = catalogueRestaurants.filter((restaurant) =>
    (!selectedCuisine || selectedCuisine === restaurant.cuisine) &&
    (!openOnly || restaurant.is_open),
  );
  if (sort === "price") restaurants.sort((left, right) => left.min_price - right.min_price);
  if (sort === "eta") restaurants.sort((left, right) =>
    (left.eta_minutes ?? Number.MAX_SAFE_INTEGER) - (right.eta_minutes ?? Number.MAX_SAFE_INTEGER),
  );
  const scope = browseCity() || "all six cities";
  const query = $("#catalogue-search").value.trim();
  $("#reset-catalogue").hidden =
    !query && !selectedCuisine && !openOnly && sort === "rating" && $("#browse-city").value === "delivery";
  const noun = restaurants.length === 1 ? "restaurant" : "restaurants";
  $("#catalogue-summary").textContent =
    `${restaurants.length} ${noun} in ${scope}${selectedCuisine ? " · " + selectedCuisine : ""}${query ? " · “" + query + "”" : ""}`;
  $("#restaurant-list").replaceChildren(...restaurants.map(restaurantCard));
  $("#catalogue-status").textContent = "";
  if (!restaurants.length) {
    $("#catalogue-status").append(el("p", "", "No restaurants match these filters."));
    if (query && browseCity()) {
      $("#catalogue-status").append(action("Search all cities", "small-btn", () => {
        $("#browse-city").value = "";
        loadCatalogue();
        focusCatalogue();
      }));
    }
  }
}

function restaurantCard(restaurant) {
  const card = action("", "restaurant-card", () => showCatalogueMenu(restaurant));
  card.dataset.restaurantId = restaurant.id;
  const cover = el("span", cuisineCover(restaurant.cuisine) + " restaurant-cover");
  if (!restaurant.is_open) cover.append(el("span", "restaurant-availability", "Closed"));
  if (restaurant.eta_minutes !== null) {
    const eta = el("span", "restaurant-availability");
    eta.append(icon("timer"), el("span", "", `From ${restaurant.eta_minutes} min`));
    cover.append(eta);
  }
  const title = el("span", "restaurant-name", restaurant.name);
  const rating = el("span", "restaurant-rating");
  rating.append(icon("star"), el("span", "", restaurant.rating.toFixed(1)));
  rating.setAttribute("aria-label", `Rating ${restaurant.rating.toFixed(1)} out of 5`);
  const heading = el("span", "restaurant-card-heading");
  heading.append(title, rating);
  const details = el("span", "restaurant-details", `${restaurant.cuisine} · ${restaurant.city}`);
  const footer = el("span", "restaurant-card-footer");
  const dishLabel = restaurant.dish_count === 1 ? "dish" : "dishes";
  const menuLink = el("span", "restaurant-menu-label", "Menu");
  menuLink.append(icon("chevron-right"));
  footer.append(el("span", "", `${restaurant.dish_count} ${dishLabel} · From ${currency(restaurant.min_price)}`), menuLink);
  const content = el("span", "restaurant-card-content");
  content.append(heading, details, footer);
  card.append(cover, content);
  return card;
}

async function showCatalogueMenu(restaurant) {
  menuController?.abort();
  const controller = new AbortController();
  menuController = controller;
  openMenu = null;
  const dialog = $("#menu-dialog");
  $("#menu-photo").className = "menu-photo " + cuisineCover(restaurant.cuisine);
  $("#menu-heading").textContent = restaurant.name;
  $("#menu-meta").textContent = `${restaurant.cuisine} · ${restaurant.city} · ★ ${restaurant.rating.toFixed(1)}`;
  $("#menu-notice").hidden = true;
  $("#menu-feedback").textContent = "";
  $("#menu-search-field").hidden = true;
  $("#menu-items").replaceChildren(el("p", "catalogue-status", "Loading menu…"));
  if (!dialog.open) dialog.showModal();
  $(".menu-body").scrollTop = 0;
  try {
    const data = await request("/api/catalogue/restaurants/" + encodeURIComponent(restaurant.id) + "/menu",
      { signal: controller.signal });
    controller.signal.throwIfAborted();
    openMenu = data;
    const query = $("#catalogue-search").value.trim().toLowerCase();
    $("#menu-search").value = data.dishes.some((dish) =>
      dish.name.toLowerCase().includes(query) || dish.id.toLowerCase() === query,
    ) ? query : "";
    $("#menu-search-field").hidden = false;
    if (!data.restaurant.is_open) {
      setMenuNotice("This restaurant is closed. You can still browse its full menu.");
    } else if (restaurant.city !== profile.city) {
      setMenuNotice(`This restaurant delivers in ${restaurant.city}.`);
      $("#menu-notice").append(action("Change delivery city", "small-btn", () => {
        dialog.close();
        showProfile();
        $("#profile-form").elements.city.value = restaurant.city;
      }));
    }
    renderMenuItems();
  } catch (error) {
    if (error.name === "AbortError") return;
    $("#menu-items").replaceChildren(el("p", "catalogue-status", error.message),
      action("Retry menu", "small-btn", () => showCatalogueMenu(restaurant)));
  }
}

function setMenuNotice(message) {
  $("#menu-notice").textContent = message;
  $("#menu-notice").hidden = false;
}

function renderMenuItems() {
  if (!openMenu) return;
  const query = $("#menu-search").value.trim().toLowerCase();
  const dishes = openMenu.dishes.filter((dish) =>
    dish.name.toLowerCase().includes(query) || dish.id.toLowerCase() === query,
  );
  $("#menu-items").replaceChildren(...dishes.map(menuItem));
  if (!dishes.length) $("#menu-items").append(el("p", "catalogue-status", "No dishes match this search."));
}

function menuItem(dish) {
  const row = el("article", "menu-item");
  const body = el("div", "menu-item-body");
  const heading = el("h3", "", dish.name);
  const details = el("p", "menu-item-details");
  const diet = { veg: "Vegetarian", egg: "Contains egg", nonveg: "Non-vegetarian" };
  if (dish.jain_friendly) details.append(el("span", "dish-tag", "Jain-friendly"));
  else details.append(el("span", "dish-tag", diet[dish.veg_type]));
  if (dish.eta_minutes !== null) details.append(el("span", "", `Est. ${dish.eta_minutes} min`));
  if (dish.allergens.length) {
    details.append(el("span", "", "Contains " + dish.allergens.map((value) => allergenNames[value] || value).join(", ")));
  }
  body.append(heading, details);
  if (dish.unavailable_reason && openMenu.restaurant.is_open && openMenu.restaurant.city === profile.city) {
    body.append(el("p", "menu-item-reason", dish.unavailable_reason));
  }
  const actions = el("div", "menu-item-actions");
  actions.append(el("strong", "", currency(dish.price)));
  if (!dish.unavailable_reason) {
    const button = action("", "menu-add", () => addCatalogueDish(dish, button));
    button.append(icon("plus"), el("span", "", "Add"));
    button.setAttribute("aria-label", "Add " + dish.name);
    actions.append(button);
  }
  row.append(body, actions);
  return row;
}

async function addCatalogueDish(dish, button) {
  if (mutating || busy) {
    $("#menu-feedback").textContent = "A cart update is still in progress.";
    return;
  }
  mutating = true;
  button.disabled = true;
  $("span", button).textContent = "Adding…";
  renderCart();
  try {
    cart = await request("/api/cart/items", { method: "POST", body: { dish_id: dish.id } });
    $("#messages .chat-actions")?.remove();
    $("#menu-feedback").textContent = `${dish.name} added.`;
  } catch (error) {
    if (error.name !== "AbortError") $("#menu-feedback").textContent = error.message;
  } finally {
    mutating = false;
    button.disabled = false;
    $("span", button).textContent = "Add";
    renderCart();
  }
}

function syncCatalogueCart() {
  const count = cart.items.reduce((total, line) => total + line.quantity, 0);
  const label = `${count} ${count === 1 ? "item" : "items"}`;
  $("#header-cart-count").textContent = count;
  $("#header-cart").setAttribute("aria-label", "View cart, " + label);
  $("#menu-cart-summary").textContent = count ? `${label} · ${currency(cart.total)}` : "Your cart is empty";
}
