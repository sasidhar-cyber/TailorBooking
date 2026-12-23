/* Centralized frontend API configuration for TailorBooking.
 *
 * Change the API base URL in ONE place via the server's API_BASE_URL environment
 * variable (injected into <meta name="api-base-url">) or by setting
 * window.TAILORBOOKING_API_BASE_URL before this script loads.
 *
 * Leave empty ("") for same-origin deployment (recommended on EC2 + Nginx).
 * For split-origin deployments, set e.g. "https://api.tailorbooking.example.com".
 */
(function (window) {
  "use strict";

  var meta = document.querySelector('meta[name="api-base-url"]');
  var metaValue = meta ? (meta.getAttribute("content") || "").trim() : "";
  var override = typeof window.TAILORBOOKING_API_BASE_URL === "string"
    ? window.TAILORBOOKING_API_BASE_URL.trim()
    : "";

  var baseUrl = (override || metaValue).replace(/\/+$/, "");

  window.TailorBookingConfig = Object.freeze({
    apiBaseUrl: baseUrl,
    apiPrefix: "/api",
    buildUrl: function (path) {
      var normalized = path.charAt(0) === "/" ? path : "/" + path;
      return baseUrl + this.apiPrefix + normalized;
    },
    isCrossOrigin: function () {
      if (!baseUrl) return false;
      try {
        return new URL(baseUrl, window.location.origin).origin !== window.location.origin;
      } catch (_err) {
        return false;
      }
    },
  });
})(window);
