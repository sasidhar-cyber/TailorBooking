/* TailorBooking API client and progressive form integration.
 *
 * Wires existing HTML forms to the Flask /api/* REST endpoints without altering
 * the existing layout, CSS, or visual design. Keeps native form action/method as
 * a fallback when JavaScript is unavailable.
 */
(function (window, document) {
  "use strict";

  var FLASH_STORAGE_KEY = "tailorbooking_pending_alert";

  function getCsrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.getAttribute("content")) {
      return meta.getAttribute("content");
    }
    var input = document.querySelector('input[name="csrf_token"]');
    return input ? input.value : "";
  }

  function showAlert(message, category) {
    var type = category || "info";
    var container = document.querySelector(".workspace-body") || document.querySelector("main") || document.body;
    if (!container) return;

    var existing = container.querySelector(".js-api-alert-wrapper");
    if (existing) existing.remove();

    var wrapper = document.createElement("div");
    wrapper.className = container.classList.contains("workspace-body")
      ? "mb-4 js-api-alert-wrapper"
      : "container mt-3 js-api-alert-wrapper";

    var alert = document.createElement("div");
    alert.className = "alert alert-editorial alert-" + type + " alert-dismissible fade show";
    alert.setAttribute("role", "alert");
    alert.textContent = message;

    var closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "btn-close";
    closeBtn.setAttribute("data-bs-dismiss", "alert");
    closeBtn.setAttribute("aria-label", "Close");
    alert.appendChild(closeBtn);

    wrapper.appendChild(alert);
    container.insertBefore(wrapper, container.firstChild);

    if (type === "success" || type === "info") {
      setTimeout(function () {
        if (window.bootstrap && window.bootstrap.Alert && alert.isConnected) {
          window.bootstrap.Alert.getOrCreateInstance(alert).close();
        }
      }, 5500);
    }
    alert.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function queueAlertForNextPage(message, category) {
    try {
      window.sessionStorage.setItem(
        FLASH_STORAGE_KEY,
        JSON.stringify({ message: message, category: category || "success" })
      );
    } catch (_err) {
      /* Ignore storage quota or private-mode errors */
    }
  }

  function consumePendingAlert() {
    try {
      var raw = window.sessionStorage.getItem(FLASH_STORAGE_KEY);
      if (!raw) return;
      window.sessionStorage.removeItem(FLASH_STORAGE_KEY);
      var parsed = JSON.parse(raw);
      if (parsed && parsed.message) {
        showAlert(parsed.message, parsed.category);
      }
    } catch (_err) {
      /* Ignore malformed storage values */
    }
  }

  function setButtonLoading(button, isLoading, loadingText) {
    if (!button) return;
    if (isLoading) {
      if (!button.dataset.originalHtml) {
        button.dataset.originalHtml = button.innerHTML;
      }
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
      button.innerHTML =
        '<span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span>' +
        (loadingText || "Processing...");
    } else {
      button.disabled = false;
      button.removeAttribute("aria-busy");
      if (button.dataset.originalHtml) {
        button.innerHTML = button.dataset.originalHtml;
        delete button.dataset.originalHtml;
      }
    }
  }

  function formToJson(form) {
    var data = {};
    var fd = new FormData(form);
    fd.forEach(function (value, key) {
      if (key === "csrf_token") return;
      data[key] = value;
    });
    return data;
  }

  function getSafeNextUrl(candidate) {
    if (!candidate) return "";
    try {
      var parsed = new URL(candidate, window.location.origin);
      if (
        (parsed.protocol === "http:" || parsed.protocol === "https:") &&
        parsed.origin === window.location.origin
      ) {
        return parsed.pathname + parsed.search + parsed.hash;
      }
    } catch (_err) {
      return "";
    }
    return "";
  }

  async function request(path, options) {
    var opts = options || {};
    var method = (opts.method || "GET").toUpperCase();
    var config = window.TailorBookingConfig;
    var url = config.buildUrl(path);

    var headers = { Accept: "application/json" };
    if (opts.body !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    if (method !== "GET" && method !== "HEAD" && method !== "OPTIONS") {
      var csrf = getCsrfToken();
      if (csrf) {
        headers["X-CSRFToken"] = csrf;
      }
    }

    var response = await window.fetch(url, {
      method: method,
      headers: headers,
      credentials: config.isCrossOrigin() ? "include" : "same-origin",
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    });

    var payload = {};
    var contentType = response.headers.get("content-type") || "";
    if (contentType.indexOf("application/json") !== -1) {
      payload = await response.json();
    }

    if (!response.ok) {
      var err = new Error(payload.error || "Request failed. Please try again.");
      err.status = response.status;
      err.errors = payload.errors || [];
      err.payload = payload;
      throw err;
    }
    return payload;
  }

  /* Public JS API client for TailorBooking endpoints */
  window.TailorBookingAPI = {
    request: request,
    showAlert: showAlert,
    health: function () { return request("/health"); },
    services: function () { return request("/services"); },
    publicTailors: function () { return request("/tailors/public"); },
    auth: {
      me: function () { return request("/auth/me"); },
      login: function (payload) { return request("/auth/login", { method: "POST", body: payload }); },
      register: function (payload) { return request("/auth/register", { method: "POST", body: payload }); },
      registerTailor: function (payload) { return request("/auth/register/tailor", { method: "POST", body: payload }); },
      logout: function () { return request("/auth/logout", { method: "POST", body: {} }); },
    },
    customer: {
      dashboard: function () { return request("/customer/dashboard"); },
      profile: function () { return request("/customer/profile"); },
      updateProfile: function (payload) { return request("/customer/profile", { method: "PUT", body: payload }); },
      measurements: function () { return request("/customer/measurements"); },
      updateMeasurements: function (payload) { return request("/customer/measurements", { method: "PUT", body: payload }); },
      orders: function (status) { return request("/customer/orders" + (status ? "?status=" + encodeURIComponent(status) : "")); },
      orderDetail: function (id) { return request("/customer/orders/" + encodeURIComponent(id)); },
      createOrder: function (payload) { return request("/customer/orders", { method: "POST", body: payload }); },
      appointments: function () { return request("/customer/appointments"); },
      feedback: function () { return request("/customer/feedback"); },
      submitFeedback: function (payload) { return request("/customer/feedback", { method: "POST", body: payload }); },
      escalations: function () { return request("/customer/escalations"); },
      submitEscalation: function (payload) { return request("/customer/escalations", { method: "POST", body: payload }); },
    },
    tailor: {
      dashboard: function () { return request("/tailor/dashboard"); },
      orders: function (status) { return request("/tailor/orders" + (status ? "?status=" + encodeURIComponent(status) : "")); },
      orderDetail: function (id) { return request("/tailor/orders/" + encodeURIComponent(id)); },
      updateOrder: function (id, payload) { return request("/tailor/orders/" + encodeURIComponent(id), { method: "PATCH", body: payload }); },
      schedule: function () { return request("/tailor/schedule"); },
    },
    admin: {
      dashboard: function () { return request("/admin/dashboard"); },
      customers: function () { return request("/admin/customers"); },
      tailors: function (status) { return request("/admin/tailors" + (status ? "?status=" + encodeURIComponent(status) : "")); },
      tailorDecision: function (id, action) { return request("/admin/tailors/" + encodeURIComponent(id) + "/decision", { method: "POST", body: { action: action } }); },
      updateTailor: function (id, payload) { return request("/admin/tailors/" + encodeURIComponent(id), { method: "PATCH", body: payload }); },
      orders: function (status) { return request("/admin/orders" + (status ? "?status=" + encodeURIComponent(status) : "")); },
      updateOrder: function (id, payload) { return request("/admin/orders/" + encodeURIComponent(id), { method: "PATCH", body: payload }); },
      feedback: function () { return request("/admin/feedback"); },
      respondFeedback: function (id, adminResponse) { return request("/admin/feedback/" + encodeURIComponent(id), { method: "PATCH", body: { admin_response: adminResponse } }); },
      escalations: function (status) { return request("/admin/escalations" + (status ? "?status=" + encodeURIComponent(status) : "")); },
      updateEscalation: function (id, payload) { return request("/admin/escalations/" + encodeURIComponent(id), { method: "PATCH", body: payload }); },
    },
  };

  function bindApiForms() {
    var forms = document.querySelectorAll("form[data-api-endpoint]");
    forms.forEach(function (form) {
      form.addEventListener("submit", async function (event) {
        if (typeof form.checkValidity === "function" && !form.checkValidity()) {
          form.reportValidity();
          event.preventDefault();
          return;
        }
        event.preventDefault();

        var endpoint = form.getAttribute("data-api-endpoint");
        var method = form.getAttribute("data-api-method") || "POST";
        var loadingLabel = form.getAttribute("data-api-loading") || "Saving...";
        var shouldReload = form.getAttribute("data-api-reload") === "true";
        var followRedirect = form.getAttribute("data-api-redirect") === "true";
        var submitBtn = event.submitter || form.querySelector('button[type="submit"], input[type="submit"]');
        var payload = formToJson(form);

        setButtonLoading(submitBtn, true, loadingLabel);
        try {
          var result = await request(endpoint, { method: method, body: payload });
          var message = result.message || "Changes saved successfully.";
          var alertCategory =
            result.notification && result.notification.status === "failed"
              ? "warning"
              : "success";

          if (followRedirect && result.redirect_url) {
            var nextParam = "";
            if (form.getAttribute("data-api-form") === "login") {
              nextParam = getSafeNextUrl(new URLSearchParams(window.location.search).get("next"));
            }
            queueAlertForNextPage(message, alertCategory);
            window.location.assign(nextParam || result.redirect_url);
            return;
          }

          if (shouldReload) {
            queueAlertForNextPage(message, alertCategory);
            window.location.reload();
            return;
          }

          showAlert(message, alertCategory);
          setButtonLoading(submitBtn, false);
        } catch (err) {
          var detail = err.errors && err.errors.length > 1 ? err.errors.join(" ") : err.message;
          showAlert(detail || "Unable to complete your request. Please try again.", "danger");
          setButtonLoading(submitBtn, false);
        }
      });
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    consumePendingAlert();
    bindApiForms();
  });
})(window, document);
