/* TailorBooking UI interactions */
document.addEventListener("DOMContentLoaded", function () {
  // Mobile sidebar drawer
  const sidebar = document.getElementById("dashboardSidebar");
  const overlay = document.getElementById("sidebarOverlay");
  const toggleBtn = document.getElementById("sidebarToggleBtn");

  if (toggleBtn && sidebar && overlay) {
    const closeSidebar = () => {
      sidebar.classList.remove("open");
      overlay.classList.remove("show");
    };
    toggleBtn.addEventListener("click", () => {
      sidebar.classList.toggle("open");
      overlay.classList.toggle("show");
    });
    overlay.addEventListener("click", closeSidebar);
  }

  // Underline role selector on login page
  const roleButtons = document.querySelectorAll("[data-role-option]");
  const roleInput = document.getElementById("loginRoleInput");
  if (roleButtons.length && roleInput) {
    roleButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        roleInput.value = btn.getAttribute("data-role-option");
        roleButtons.forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
      });
    });
  }

  // Booking page: service selection + live estimate & turnaround date calculation
  const serviceSelect = document.getElementById("serviceTypeSelect");
  const serviceRows = document.querySelectorAll("[data-service-name]");
  const summaryName = document.getElementById("summaryServiceName");
  const summaryCategory = document.getElementById("summaryServiceCategory");
  const summaryPrice = document.getElementById("summaryServicePrice");
  const summaryDays = document.getElementById("summaryServiceDays");
  const pickupInput = document.getElementById("pickupDateInput");
  const deliveryInput = document.getElementById("deliveryDateInput");

  function addDays(dateStr, days) {
    if (!dateStr) return "";
    const dt = new Date(dateStr + "T00:00:00");
    if (Number.isNaN(dt.getTime())) return "";
    dt.setDate(dt.getDate() + days);
    return dt.toISOString().split("T")[0];
  }

  function syncServiceSummary() {
    if (!serviceSelect) return;
    const option = serviceSelect.options[serviceSelect.selectedIndex];
    const name = option ? option.value : "";
    const price = option ? option.getAttribute("data-price") : "0";
    const category = option ? option.getAttribute("data-category") : "—";
    const days = parseInt(option ? option.getAttribute("data-days") || "0" : "0", 10);

    serviceRows.forEach((row) => {
      row.classList.toggle("selected", row.getAttribute("data-service-name") === name);
    });

    if (summaryName) summaryName.textContent = name || "Select a service";
    if (summaryCategory) summaryCategory.textContent = name ? category : "—";
    if (summaryPrice) {
      summaryPrice.textContent = name
        ? "₹" + Number(price || 0).toLocaleString("en-IN")
        : "₹0";
    }
    if (summaryDays) {
      summaryDays.textContent = days > 0 ? days + " days (typical)" : "—";
    }
    if (pickupInput && deliveryInput && days > 0 && pickupInput.value && !deliveryInput.dataset.touched) {
      deliveryInput.value = addDays(pickupInput.value, days);
    }
  }

  if (serviceSelect) {
    serviceSelect.addEventListener("change", syncServiceSummary);
    serviceRows.forEach((row) => {
      row.addEventListener("click", () => {
        serviceSelect.value = row.getAttribute("data-service-name") || "";
        syncServiceSummary();
      });
    });
    if (deliveryInput) {
      deliveryInput.addEventListener("change", () => {
        deliveryInput.dataset.touched = "true";
      });
    }
    if (pickupInput) {
      pickupInput.addEventListener("change", () => {
        if (deliveryInput) {
          deliveryInput.min = pickupInput.value;
          delete deliveryInput.dataset.touched;
        }
        syncServiceSummary();
      });
    }
    syncServiceSummary();
  }

  // Booking form: keep the fabric and quantity summary in sync.
  const fabricTypeSelect = document.getElementById("fabric_type");
  const fabricColorInput = document.getElementById("fabric_color");
  const quantityInput = document.getElementById("garment_quantity");
  const fabricSourceInputs = document.querySelectorAll('input[name="fabric_source"]');
  const summaryFabricSource = document.getElementById("summaryFabricSource");
  const summaryFabricType = document.getElementById("summaryFabricType");
  const summaryQuantity = document.getElementById("summaryQuantity");

  function syncFabricSummary() {
    const selectedSource = document.querySelector('input[name="fabric_source"]:checked');
    if (summaryFabricSource) {
      summaryFabricSource.textContent = selectedSource
        ? (selectedSource.value === "Atelier Collection" ? "Atelier collection" : "Customer provided")
        : "Customer Provided";
    }
    if (summaryFabricType && fabricTypeSelect) {
      const fabric = fabricTypeSelect.value || "Not selected";
      const colour = fabricColorInput && fabricColorInput.value.trim();
      summaryFabricType.textContent = colour ? fabric + " · " + colour : fabric;
    }
    if (summaryQuantity && quantityInput) {
      summaryQuantity.textContent = quantityInput.value || "1";
    }
  }

  if (fabricTypeSelect) fabricTypeSelect.addEventListener("change", syncFabricSummary);
  if (fabricColorInput) fabricColorInput.addEventListener("input", syncFabricSummary);
  if (quantityInput) quantityInput.addEventListener("input", syncFabricSummary);
  fabricSourceInputs.forEach((input) => input.addEventListener("change", syncFabricSummary));
  syncFabricSummary();

  // Tailor progress milestone presets
  const milestoneButtons = document.querySelectorAll("[data-progress-preset]");
  const progressSlider = document.getElementById("progressPercentInput");
  const progressLabel = document.getElementById("progressPercentLabel");
  const progressNote = document.getElementById("progressNoteInput");
  if (progressSlider && progressLabel) {
    progressSlider.addEventListener("input", () => {
      progressLabel.textContent = progressSlider.value + "%";
    });
    milestoneButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        const pct = btn.getAttribute("data-progress-preset");
        const label = btn.getAttribute("data-progress-label");
        progressSlider.value = pct;
        progressLabel.textContent = pct + "%";
        if (progressNote && label) {
          progressNote.value = label + " completed.";
        }
      });
    });
  }

  // Auto-dismiss info/success notices
  document.querySelectorAll(".alert.auto-dismiss").forEach((el) => {
    setTimeout(() => {
      if (window.bootstrap && window.bootstrap.Alert) {
        window.bootstrap.Alert.getOrCreateInstance(el).close();
      }
    }, 5500);
  });
});
