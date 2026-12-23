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
  const fabricSelect = document.getElementById("fabric_type");
  const fabricSource = document.getElementById("fabricSource");
  const summaryFabric = document.getElementById("summaryFabricType");
  const summaryFabricSource = document.getElementById("summaryFabricSource");

  function syncFabricSummary() {
    if (summaryFabric && fabricSelect) {
      if (fabricSource && fabricSource.value === "Shop fabric" && fabricSelect.value === "Customer Provided") {
        summaryFabric.textContent = "To be chosen with shop";
      } else {
        summaryFabric.textContent = fabricSelect.value || "Not selected";
      }
    }
    if (summaryFabricSource && fabricSource) {
      summaryFabricSource.textContent =
        fabricSource.value === "Shop fabric" ? "Shop fabric" : "Own fabric";
    }
  }

  if (fabricSelect) {
    fabricSelect.addEventListener("change", syncFabricSummary);
    syncFabricSummary();
  }
  if (fabricSource) {
    fabricSource.addEventListener("change", syncFabricSummary);
  }

  // Keep appointment and delivery dates consistent.
  const appointmentInput = document.getElementById("appointment_date");
  const localDateString = (date) => {
    const year = date.getFullYear();
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const day = String(date.getDate()).padStart(2, "0");
    return `${year}-${month}-${day}`;
  };
  const today = localDateString(new Date());

  if (appointmentInput) {
    appointmentInput.min = today;
  }
  if (pickupInput) {
    pickupInput.min = today;
  }
  if (deliveryInput) {
    deliveryInput.min = pickupInput?.value || today;
  }
  if (pickupInput && deliveryInput) {
    pickupInput.addEventListener("change", () => {
      deliveryInput.min = pickupInput.value || today;
      if (deliveryInput.value && deliveryInput.value < deliveryInput.min) {
        deliveryInput.value = deliveryInput.min;
      }
    });
  }


  function addDays(dateStr, days) {
    if (!dateStr) return "";
    const dt = new Date(dateStr + "T00:00:00");
    if (Number.isNaN(dt.getTime())) return "";
    dt.setDate(dt.getDate() + days);
    return localDateString(dt);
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
