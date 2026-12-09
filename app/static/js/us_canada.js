/* ==========================================================================
   us_canada.js  -  Buy US Number (Basic & Reliable Dedicated Lines)
   Handles dual Quick Buy boxes:
     1. Basic Package (SMS Code multi-route options with different price tags)
     2. Reliable Package (Dedicated 100% Non-VoIP cellular lines)
   Features real-time search filtering, dynamic route pricing, currency flip,
   and instant checkout allocation.
   ========================================================================== */
(function () {
  "use strict";

  function formatMoney(usd, ngn) {
    if (window.TgCurrency && window.TgCurrency.format) {
      return window.TgCurrency.format(usd, { ngn: ngn });
    }
    var isUSD = window.TgCurrency && window.TgCurrency.active === "USD";
    if (isUSD) {
      return "$" + Number(usd).toFixed(2);
    }
    if (ngn != null && !isNaN(Number(ngn)) && Number(ngn) > 0) {
      return "₦" + Number(ngn).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    }
    var rate = Number(window.TG_NGN_PER_USD) || 1600;
    var raw = Number(usd) * rate;
    var nearest25 = Math.round(raw / 25.0) * 25.0;
    var maxErr = rate * 0.0051;
    var val = (Math.abs(raw - nearest25) <= maxErr) ? nearest25 : raw;
    return "₦" + val.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function initUSBoxes() {
    var root = document.querySelector("[data-usca-boxes]");
    if (!root) return;

    var endpoint = root.getAttribute("data-endpoint") || "/api/purchase-us-canada";
    var config = {};
    var scriptEl = document.getElementById("usca-config-data");
    if (scriptEl && scriptEl.textContent) {
      try {
        config = JSON.parse(scriptEl.textContent);
      } catch (e) {
        console.error("Could not parse usca-config-data:", e);
      }
    }
    if (!config || !config.basic_services || config.basic_services.length === 0) {
      try {
        config = JSON.parse(root.getAttribute("data-config") || "{}");
      } catch (e) {
        config = {};
      }
    }

    var basicServices = config.basic_services || [];
    var premiumServices = config.premium_services || [];

    // Setup Box 1: Basic
    var basicBox = root.querySelector('[data-box="basic"]');
    setupBox(basicBox, {
      type: "basic",
      packageId: "basic_pool",
      services: basicServices,
      endpoint: endpoint,
    });

    // Setup Box 2: Premium / Reliable
    var premBox = root.querySelector('[data-box="premium"]');
    setupBox(premBox, {
      type: "premium",
      packageId: "reliable_non_voip",
      services: premiumServices,
      endpoint: endpoint,
    });

    // Update package explanation cards on currency change
    updateStaticPackageRanges();
    document.addEventListener("currencychange", function () {
      updateStaticPackageRanges();
    });
  }

  function updateStaticPackageRanges() {
    var isUSD = window.TgCurrency && window.TgCurrency.active === "USD";
    document.querySelectorAll(".pkg-card-static [data-range-ngn]").forEach(function (el) {
      var ngn = el.getAttribute("data-range-ngn");
      var usd = el.getAttribute("data-range-usd");
      el.textContent = isUSD ? usd : ngn;
    });
  }

  function setupBox(boxEl, opts) {
    if (!boxEl) return;

    var searchInput = boxEl.querySelector("[data-search-input]");
    var clearBtn = boxEl.querySelector("[data-clear-btn]");
    var dropdownMenu = boxEl.querySelector("[data-dropdown-menu]");
    var selectEl = boxEl.querySelector("[data-service-select]");
    var operatorSelect = boxEl.querySelector("[data-operator-select]");
    var operatorField = boxEl.querySelector("[data-operator-field]");
    var priceEl = boxEl.querySelector("[data-price-val]");
    var submitBtn = boxEl.querySelector("[data-submit-btn]");
    var allServices = opts.services || [];
    var currentFiltered = allServices.slice();
    var selectedItem = null;
    var selectedOperator = null;
    var highlightedIndex = -1;
    var isOpen = false;

    function renderOperatorsForService(s) {
      if (!operatorSelect) return;
      if (s && s.operators && s.operators.length > 0) {
        operatorSelect.innerHTML = "";
        s.operators.forEach(function (op) {
          var opt = document.createElement("option");
          opt.value = op.operator_id;
          var tag = op.is_tmobile ? " (Recommended)" : "";
          opt.textContent = op.operator_name + tag + "  —  " + formatMoney(op.price_usd, op.price_ngn);
          operatorSelect.appendChild(opt);
        });
        if (operatorField) operatorField.style.display = "block";
        // Pre-select first operator (T-Mobile)
        selectedOperator = s.operators[0];
        operatorSelect.value = selectedOperator.operator_id;
      } else {
        selectedOperator = null;
        if (operatorField) {
          operatorField.style.display = "block";
          if (operatorSelect) operatorSelect.innerHTML = "<option disabled selected>Standard Route</option>";
        }
      }
    }

    if (operatorSelect) {
      operatorSelect.addEventListener("change", function () {
        var opId = operatorSelect.value;
        if (selectedItem && selectedItem.operators) {
          var matchedOp = selectedItem.operators.filter(function (op) {
            return String(op.operator_id) === String(opId);
          })[0];
          if (matchedOp) {
            selectedOperator = matchedOp;
            updatePriceDisplay();
          }
        }
      });
    }

    function openDropdown() {
      if (!dropdownMenu) return;
      isOpen = true;
      dropdownMenu.classList.add("is-open");
      dropdownMenu.style.display = "block";
      renderDropdownItems(currentFiltered);
      scrollHighlightedIntoView();
    }

    function closeDropdown() {
      if (!dropdownMenu) return;
      isOpen = false;
      dropdownMenu.classList.remove("is-open");
      dropdownMenu.style.display = "none";
      highlightedIndex = -1;
    }

    function scrollHighlightedIntoView() {
      if (!dropdownMenu || highlightedIndex < 0) return;
      var items = dropdownMenu.querySelectorAll(".search-dropdown-item");
      if (items[highlightedIndex]) {
        items[highlightedIndex].scrollIntoView({ block: "nearest" });
      }
    }

    function renderDropdownItems(items) {
      if (!dropdownMenu) return;
      dropdownMenu.innerHTML = "";

      if (!items || items.length === 0) {
        var emptyEl = document.createElement("div");
        emptyEl.className = "search-dropdown-empty";
        emptyEl.textContent = "No services match your search";
        dropdownMenu.appendChild(emptyEl);
        return;
      }

      var MAX_RENDER = 250;
      var toRender = items.slice(0, MAX_RENDER);

      toRender.forEach(function (s, idx) {
        var itemEl = document.createElement("div");
        itemEl.className = "search-dropdown-item";
        if (selectedItem && selectedItem.id === s.id) {
          itemEl.classList.add("is-selected");
        }
        if (idx === highlightedIndex) {
          itemEl.classList.add("is-highlighted");
        }

        var iconLetter = (s.service_name || s.name || "S").charAt(0).toUpperCase();
        var routeDesc = s.quality || (opts.type === "premium" ? "100% Non-VoIP Cellular" : "High-Delivery Pool");

        itemEl.innerHTML =
          '<div class="search-dropdown-item-left">' +
            '<span class="search-dropdown-item-icon">' + iconLetter + '</span>' +
            '<div class="search-dropdown-item-info">' +
              '<span class="search-dropdown-item-name">' + (s.name || s.service_name) + '</span>' +
              '<span class="search-dropdown-item-route">' + routeDesc + '</span>' +
            '</div>' +
          '</div>' +
          '<span class="search-dropdown-item-price">' + formatMoney(s.price_usd, s.price_ngn) + '</span>';

        itemEl.addEventListener("mousedown", function (e) {
          e.preventDefault(); // prevent input blur
          chooseService(s);
          closeDropdown();
        });

        dropdownMenu.appendChild(itemEl);
      });

      if (items.length > MAX_RENDER) {
        var footer = document.createElement("div");
        footer.className = "search-dropdown-empty";
        footer.style.padding = "8px 12px";
        footer.style.fontSize = "0.7rem";
        footer.style.borderTop = "1px solid var(--border)";
        footer.textContent = "Showing " + MAX_RENDER + " of " + items.length + " matching services — type to narrow down";
        dropdownMenu.appendChild(footer);
      }
    }

    function chooseService(s) {
      if (!s) return;
      selectedItem = s;
      if (selectEl) {
        var opt = selectEl.querySelector('option[value="' + s.id + '"]');
        if (!opt) {
          opt = document.createElement("option");
          opt.value = s.id;
          opt.textContent = s.name || s.service_name;
          selectEl.prepend(opt);
        }
        selectEl.value = s.id;
      }
      if (searchInput) {
        searchInput.value = s.service_name || s.name;
        if (clearBtn) clearBtn.style.display = "inline-block";
      }
      renderOperatorsForService(s);
      updatePriceDisplay();
      if (submitBtn) submitBtn.disabled = false;
    }

    function renderOptions(items, preserveSelectionId) {
      if (!selectEl) return;
      selectEl.innerHTML = "";

      if (!items || items.length === 0) {
        var noneOpt = document.createElement("option");
        noneOpt.disabled = true;
        noneOpt.selected = true;
        noneOpt.textContent = "No services match your search";
        selectEl.appendChild(noneOpt);
        selectedItem = null;
        selectedOperator = null;
        if (priceEl) {
          priceEl.setAttribute("data-usd", "0");
          priceEl.removeAttribute("data-ngn");
          priceEl.textContent = formatMoney(0);
        }
        if (submitBtn) submitBtn.disabled = true;
        return;
      }

      var frag = document.createDocumentFragment();
      var selectedTargetId = preserveSelectionId || (selectedItem ? selectedItem.id : (items[0] ? items[0].id : null));

      items.forEach(function (s) {
        var opt = document.createElement("option");
        opt.value = s.id;
        opt.textContent = s.name || s.service_name;
        frag.appendChild(opt);
      });

      selectEl.appendChild(frag);

      if (selectedTargetId) {
        selectEl.value = selectedTargetId;
      }
      if (!selectEl.value && selectEl.options.length > 0) {
        selectEl.selectedIndex = 0;
      }

      var currentVal = selectEl.value;
      selectedItem = allServices.filter(function (s) { return s.id === currentVal; })[0] || items[0];
      renderOperatorsForService(selectedItem);
      updatePriceDisplay();
      if (submitBtn) submitBtn.disabled = false;
    }

    function updatePriceDisplay() {
      if (!selectedItem || !priceEl) return;
      var activeUsd = selectedOperator ? selectedOperator.price_usd : selectedItem.price_usd;
      var activeNgn = selectedOperator ? selectedOperator.price_ngn : selectedItem.price_ngn;
      var usdStr = String(activeUsd);
      priceEl.setAttribute("data-usd", usdStr);
      if (activeNgn != null && !isNaN(Number(activeNgn)) && Number(activeNgn) > 0) {
        priceEl.setAttribute("data-ngn", String(activeNgn));
      } else {
        priceEl.removeAttribute("data-ngn");
      }
      if (window.TgCurrency && window.TgCurrency.render) {
        window.TgCurrency.render(priceEl.parentNode);
      } else {
        priceEl.textContent = formatMoney(usdStr, activeNgn);
      }
    }

    // Filter services on search typing & open dropdown
    if (searchInput) {
      searchInput.addEventListener("focus", function () {
        openDropdown();
        if (searchInput.value) {
          searchInput.select();
        }
      });

      searchInput.addEventListener("click", function () {
        openDropdown();
      });

      searchInput.addEventListener("input", function () {
        var q = searchInput.value.trim().toLowerCase();
        if (clearBtn) {
          clearBtn.style.display = q ? "inline-block" : "none";
        }
        if (!q) {
          currentFiltered = allServices.slice();
        } else {
          currentFiltered = allServices.filter(function (s) {
            var n = (s.name || "").toLowerCase();
            var sn = (s.service_name || "").toLowerCase();
            var sc = (s.service_code || "").toLowerCase();
            var ql = (s.quality || "").toLowerCase();
            return n.indexOf(q) > -1 || sn.indexOf(q) > -1 || sc.indexOf(q) > -1 || ql.indexOf(q) > -1;
          });
        }
        highlightedIndex = currentFiltered.length > 0 ? 0 : -1;
        renderOptions(currentFiltered, selectedItem ? selectedItem.id : null);
        openDropdown();
      });

      // Keyboard navigation
      searchInput.addEventListener("keydown", function (e) {
        if (!isOpen && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
          openDropdown();
          return;
        }

        if (e.key === "ArrowDown") {
          e.preventDefault();
          if (currentFiltered.length > 0) {
            highlightedIndex = (highlightedIndex + 1) % currentFiltered.length;
            renderDropdownItems(currentFiltered);
            scrollHighlightedIntoView();
          }
        } else if (e.key === "ArrowUp") {
          e.preventDefault();
          if (currentFiltered.length > 0) {
            highlightedIndex = (highlightedIndex - 1 + currentFiltered.length) % currentFiltered.length;
            renderDropdownItems(currentFiltered);
            scrollHighlightedIntoView();
          }
        } else if (e.key === "Enter") {
          e.preventDefault();
          if (highlightedIndex >= 0 && currentFiltered[highlightedIndex]) {
            chooseService(currentFiltered[highlightedIndex]);
            closeDropdown();
          } else if (currentFiltered.length > 0) {
            chooseService(currentFiltered[0]);
            closeDropdown();
          }
        } else if (e.key === "Escape") {
          closeDropdown();
        }
      });
    }

    // Clear search button
    if (clearBtn) {
      clearBtn.addEventListener("click", function (e) {
        e.preventDefault();
        e.stopPropagation();
        searchInput.value = "";
        clearBtn.style.display = "none";
        currentFiltered = allServices.slice();
        renderOptions(currentFiltered, selectedItem ? selectedItem.id : null);
        searchInput.focus();
        openDropdown();
      });
    }

    // Close dropdown on click outside
    document.addEventListener("click", function (e) {
      if (!boxEl.contains(e.target)) {
        closeDropdown();
      }
    });

    // Update on select change
    selectEl.addEventListener("change", function () {
      var val = selectEl.value;
      var matched = allServices.filter(function (s) { return s.id === val; })[0];
      if (matched) {
        chooseService(matched);
      }
    });

    // Initial render
    renderOptions(currentFiltered);
    if (clearBtn) {
      clearBtn.style.display = (searchInput && searchInput.value) ? "inline-block" : "none";
    }

    // Submit purchase
    if (submitBtn) {
      submitBtn.addEventListener("click", function () {
        if (!selectedItem || submitBtn.disabled) {
          if (window.toast) window.toast("Please choose a service first.", "error");
          return;
        }

        var origHtml = submitBtn.innerHTML;
        submitBtn.disabled = true;
        submitBtn.classList.add("is-loading");
        submitBtn.setAttribute("aria-busy", "true");
        submitBtn.innerHTML = '<span class="spinner"></span> <span>Ordering Number...</span>';

        var chosenPrice = selectedOperator ? selectedOperator.price_usd : selectedItem.price_usd;
        var chosenPriceNgn = selectedOperator ? selectedOperator.price_ngn : selectedItem.price_ngn;
        var chosenOperatorName = selectedOperator ? (selectedOperator.operator_name || selectedOperator.operator_id) : (selectedItem.operator || "auto");
        var chosenOperatorId = selectedOperator ? selectedOperator.operator_id : null;
        var chosenProductId = selectedOperator ? (selectedOperator.cheapest_product_id || selectedOperator.product_id) : (selectedItem.cheapest_product_id || selectedItem.product_id);
        var chosenCatalogProductId = selectedOperator ? selectedOperator.catalog_product_id : selectedItem.catalog_product_id;

        var payload = {
          country_code: "US",
          package_id: opts.packageId,
          service_name: selectedItem.service_name || selectedItem.name,
          service_code: selectedItem.service_code,
          provider_id: chosenOperatorName,
          operator_id: chosenOperatorId,
          product_id: chosenProductId,
          catalog_product_id: chosenCatalogProductId,
          price: chosenPrice,
          price_ngn: chosenPriceNgn,
        };

        fetch(opts.endpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        })
          .then(function (res) {
            if (res.status === 401) {
              window.location.href = "/auth/login";
              throw new Error("Please sign in to complete your order.");
            }
            return res.json().then(function (data) { return { ok: res.ok, data: data }; });
          })
          .then(function (r) {
            if (!r.ok) {
              var errObj = new Error(r.data.message || "Could not allocate number.");
              errObj.carrierFailed = !!r.data.carrier_failed;
              throw errObj;
            }
            submitBtn.innerHTML = '<span class="spinner"></span> <span>Number Allocated! Redirecting...</span>';
            if (window.toast) window.toast(r.data.message || "Number ordered successfully!", "success");
            setTimeout(function () {
              window.location.href = r.data.redirect_url || "/sims/my-sims";
            }, 600);
          })
          .catch(function (err) {
            var errMsg = err.message || "This number didn't go through. Please try another carrier or contact the Admin for further assistance.";
            var isBalanceErr = errMsg.toLowerCase().indexOf("balance") !== -1 || errMsg.toLowerCase().indexOf("top up") !== -1;
            if ((err.carrierFailed || !isBalanceErr) && window.tgFlashCarrierAssist) {
              window.tgFlashCarrierAssist(errMsg, "warning", false);
            } else if (window.toast) {
              window.toast(errMsg, "error");
            }
            submitBtn.disabled = false;
            submitBtn.classList.remove("is-loading");
            submitBtn.removeAttribute("aria-busy");
            submitBtn.innerHTML = origHtml;
          });
      });
    }

    document.addEventListener("currencychange", function () {
      if (selectedItem) {
        renderOperatorsForService(selectedItem);
      }
      updatePriceDisplay();
      renderOptions(currentFiltered, selectedItem ? selectedItem.id : null);
      if (isOpen) {
        renderDropdownItems(currentFiltered);
      }
    });
  }

  function init() {
    initUSBoxes();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
