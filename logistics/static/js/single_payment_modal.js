(function () {
  "use strict";

  const METHOD_UI = {
    pago_movil: { icon: "smartphone", shortLabel: "Pago Móvil" },
    bolivares_transfer: { icon: "swap_horiz", shortLabel: "Transferencia" },
    punto_venta: { icon: "credit_card", shortLabel: "Punto Venta" },
    bolivares_cash: { icon: "payments", shortLabel: "Efectivo Bs." },
    usd_cash: { icon: "attach_money", shortLabel: "Divisas ($)" },
  };

  const state = {
    invoiceId: null,
    invoiceDetail: null,
    paymentMethods: [],
    banks: [],
    paymentList: [],
    totalDebtBs: 0,
    historicalPaidBs: 0,
    exchangeRate: 1,
    allowPartialPayments: true,
    isSubmitting: false,
    quoteOnConfirm: null,
  };

  function getCookie(name) {
    const value = `; ${document.cookie}`;
    const parts = value.split(`; ${name}=`);
    if (parts.length === 2) return parts.pop().split(";").shift();
    return "";
  }

  function formatBs(amount) {
    const num = Number(amount) || 0;
    return `Bs. ${num.toLocaleString("es-VE", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    })}`;
  }

  function formatUsd(amount) {
    const num = Number(amount) || 0;
    return `$${num.toFixed(2)}`;
  }

  function round2(num) {
    return Math.round((Number(num) + Number.EPSILON) * 100) / 100;
  }

  function todayIso() {
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, "0");
    const d = String(now.getDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
  }

  function getMethodObj(code) {
    return state.paymentMethods.find((m) => m.code === code) || null;
  }

  function getSessionPaidBs() {
    return round2(
      state.paymentList.reduce((acc, item) => acc + (Number(item.amount_bs) || 0), 0)
    );
  }

  function getRemainingDebtBs() {
    const rem = round2(state.totalDebtBs - state.historicalPaidBs - getSessionPaidBs());
    return rem > 0 ? rem : 0;
  }

  function showSinglePaymentError(msg) {
    const modal = document.getElementById("single-payment-error-modal");
    const content = document.getElementById("single-payment-error-modal-content");
    const msgEl = document.getElementById("single-payment-error-modal-message");
    if (!modal || !msgEl) {
      alert(msg);
      return;
    }
    msgEl.textContent = msg;
    modal.classList.remove("hidden");
    requestAnimationFrame(() => {
      content.classList.remove("scale-95", "opacity-0");
      content.classList.add("scale-100", "opacity-100");
    });
  }

  window.closeSinglePaymentErrorModal = function () {
    const modal = document.getElementById("single-payment-error-modal");
    const content = document.getElementById("single-payment-error-modal-content");
    if (!modal) return;
    content.classList.remove("scale-100", "opacity-100");
    content.classList.add("scale-95", "opacity-0");
    setTimeout(() => {
      modal.classList.add("hidden");
    }, 200);
  };

  function setInlineRefError(msg) {
    const errEl = document.getElementById("payment-reference-error");
    const refInput = document.getElementById("payment-reference");
    if (!errEl) return;
    if (msg) {
      errEl.textContent = msg;
      errEl.classList.remove("hidden");
      if (refInput) refInput.classList.add("border-rose-500");
    } else {
      errEl.textContent = "";
      errEl.classList.add("hidden");
      if (refInput) refInput.classList.remove("border-rose-500");
    }
  }

  function updateUsdHint() {
    const amountInput = document.getElementById("payment-amount");
    const hintEl = document.getElementById("payment-amount-usd-hint");
    if (!amountInput || !hintEl) return;
    const bs = parseFloat(amountInput.value) || 0;
    const rate = state.exchangeRate > 0 ? state.exchangeRate : 1;
    hintEl.textContent = `≈ ${formatUsd(bs / rate)} (BCV ${rate.toFixed(4)})`;
  }

  function recalculateEffectiveTotalForSelectedMethod() {
    if (!state.invoiceDetail) return;
    if (state.historicalPaidBs > 0 || state.paymentList.length > 0) return;

    const methodHidden = document.getElementById("payment-method");
    const selectedCode = methodHidden ? methodHidden.value : state.invoiceDetail.payment_method;
    const baseBs = parseFloat(state.invoiceDetail.base_total_bs) || 0;
    const igtfPct = parseFloat(state.invoiceDetail.igtf_rate_pct) || 3;

    if (selectedCode === "usd_cash") {
      state.totalDebtBs = round2(baseBs * (1 + igtfPct / 100));
    } else if (selectedCode) {
      state.totalDebtBs = round2(baseBs);
    }
  }

  function renderMethodCards() {
    const container = document.getElementById("payment-method-cards");
    const methodHidden = document.getElementById("payment-method");
    if (!container || !methodHidden) return;

    const activeCode = methodHidden.value || (state.invoiceDetail && state.invoiceDetail.payment_method) || (state.paymentMethods[0] && state.paymentMethods[0].code) || "";
    methodHidden.value = activeCode;

    container.innerHTML = "";
    state.paymentMethods.forEach((m) => {
      const ui = METHOD_UI[m.code] || { icon: "payments", shortLabel: m.label };
      const isSelected = m.code === activeCode;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = isSelected
        ? "flex flex-col items-center justify-center gap-1 p-2.5 rounded-xl border-2 text-white font-bold text-[11px] transition-all cursor-pointer shadow-xs"
        : "flex flex-col items-center justify-center gap-1 p-2.5 rounded-xl border bg-white hover:bg-[#FAF9F6] text-slate-700 font-semibold text-[11px] transition-all cursor-pointer";
      btn.style.cssText = isSelected
        ? "background: var(--color-secondary); border-color: var(--color-primary);"
        : "border-color: #E2E0D8;";
      btn.innerHTML = `
        <span class="material-symbols-outlined text-[18px]" style="${isSelected ? 'color: var(--color-primary);' : ''}">${ui.icon}</span>
        <span class="leading-tight text-center">${ui.shortLabel}</span>
      `;
      btn.addEventListener("click", () => {
        methodHidden.value = m.code;
        renderMethodCards();
        onMethodChange();
      });
      container.appendChild(btn);
    });
  }

  function populateSelects() {
    const methodHidden = document.getElementById("payment-method");
    const bankSelect = document.getElementById("payment-bank");
    if (methodHidden) {
      methodHidden.value =
        (state.invoiceDetail && state.invoiceDetail.payment_method) ||
        (state.paymentMethods[0] && state.paymentMethods[0].code) ||
        "";
    }
    renderMethodCards();

    if (bankSelect) {
      bankSelect.innerHTML = '<option value="">Seleccione un banco</option>';
      state.banks.forEach((b) => {
        const opt = document.createElement("option");
        opt.value = b;
        opt.textContent = b;
        bankSelect.appendChild(opt);
      });
    }
  }

  function onMethodChange() {
    const methodHidden = document.getElementById("payment-method");
    const bankContainer = document.getElementById("bank-field-container");
    const bankSelect = document.getElementById("payment-bank");
    const refInput = document.getElementById("payment-reference");
    const refReq = document.getElementById("payment-reference-required");
    if (!methodHidden) return;

    setInlineRefError("");
    const methodObj = getMethodObj(methodHidden.value);
    if (methodObj && methodObj.bank_required) {
      bankContainer.classList.remove("hidden");
    } else {
      bankContainer.classList.add("hidden");
      if (bankSelect) bankSelect.value = "";
    }

    if (refInput) {
      refInput.value = "";
      if (methodObj && methodObj.is_cash) {
        refInput.maxLength = 16;
        refInput.inputMode = "text";
        refInput.placeholder = "Ej. REF123456 (máx. 16 alfanuméricos)";
        if (refReq) refReq.textContent = "*";
        refInput.oninput = function () {
          this.value = this.value.replace(/[^a-zA-Z0-9]/g, "").slice(0, 16);
        };
      } else {
        refInput.maxLength = 20;
        refInput.inputMode = "numeric";
        refInput.placeholder = "De 6 a 20 dígitos numéricos";
        if (refReq) refReq.textContent = "*";
        refInput.oninput = function () {
          this.value = this.value.replace(/[^0-9]/g, "").slice(0, 20);
        };
      }
    }

    recalculateEffectiveTotalForSelectedMethod();
    renderSummaryAndInputs();
  }

  function renderSummaryAndInputs() {
    const listEl = document.getElementById("payment-methods-list");
    const emptyEl = document.getElementById("payment-list-empty");
    const totalDebtEl = document.getElementById("modal-total-debt");
    const histContainer = document.getElementById("modal-historical-container");
    const histEl = document.getElementById("modal-historical-paid");
    const remEl = document.getElementById("modal-remaining-balance");
    const statusPending = document.getElementById("payment-status-pending");
    const statusPendingAmt = document.getElementById("status-pending-amount");
    const coveredMsg = document.getElementById("payment-covered-message");
    const statusCoveredAmt = document.getElementById("status-covered-amount");
    const amountInput = document.getElementById("payment-amount");
    const addBtn = document.getElementById("btn-add-payment-method");

    const remaining = getRemainingDebtBs();

    if (totalDebtEl) totalDebtEl.textContent = formatBs(state.totalDebtBs);
    if (histContainer && histEl) {
      if (state.historicalPaidBs > 0) {
        histContainer.classList.remove("hidden");
        histEl.textContent = formatBs(state.historicalPaidBs);
      } else {
        histContainer.classList.add("hidden");
      }
    }
    if (remEl) remEl.textContent = formatBs(remaining);
    if (statusPendingAmt) statusPendingAmt.textContent = formatBs(remaining);
    if (statusCoveredAmt) statusCoveredAmt.textContent = formatBs(state.totalDebtBs);

    if (listEl) {
      if (state.paymentList.length === 0) {
        listEl.innerHTML = "";
        if (emptyEl) {
          emptyEl.classList.remove("hidden");
          listEl.appendChild(emptyEl);
        }
      } else {
        listEl.innerHTML = "";
        state.paymentList.forEach((item) => {
          const row = document.createElement("div");
          row.className =
            "bg-white border border-slate-200 rounded-xl px-3.5 py-2.5 flex items-center justify-between gap-3 shadow-xs";
          const bankLine = item.bank_name
            ? `<div class="text-[11px] text-slate-600 truncate">${item.bank_name}</div>`
            : "";
          const refLine = item.reference
            ? `<div class="text-[11px] text-slate-500 font-mono truncate">• Ref: ${item.reference}</div>`
            : `<div class="text-[11px] text-slate-400 font-mono truncate">• ${item.payment_date}</div>`;
          row.innerHTML = `
            <div class="flex items-center gap-2.5 min-w-0">
              <div class="w-8 h-8 rounded-lg bg-emerald-50 text-emerald-700 flex items-center justify-center shrink-0">
                <span class="material-symbols-outlined text-[18px]">payments</span>
              </div>
              <div class="min-w-0">
                <div class="text-xs font-extrabold text-slate-900 truncate">${item.method_label}</div>
                ${bankLine}
                ${refLine}
              </div>
            </div>
            <div class="flex items-center gap-2.5 shrink-0">
              <span class="text-sm font-mono font-extrabold text-emerald-700">${formatBs(item.amount_bs)}</span>
              <button type="button" data-remove-id="${item.id}"
                class="text-rose-500 hover:text-rose-700 hover:bg-rose-50 p-1 rounded-lg transition-colors cursor-pointer"
                title="Quitar abono">
                <span class="material-symbols-outlined text-[18px]">delete</span>
              </button>
            </div>
          `;
          row.querySelector("[data-remove-id]").addEventListener("click", () => {
            removePaymentMethod(item.id);
          });
          listEl.appendChild(row);
        });
      }
    }

    const isCovered = remaining <= 0.009;
    if (statusPending) statusPending.classList.toggle("hidden", isCovered);
    if (coveredMsg) coveredMsg.classList.toggle("hidden", !isCovered);

    if (addBtn) {
      addBtn.disabled = isCovered || !state.allowPartialPayments;
      addBtn.classList.toggle("opacity-50", isCovered);
      addBtn.classList.toggle("cursor-not-allowed", isCovered);
      addBtn.classList.toggle("hidden", !state.allowPartialPayments);
    }

    if (amountInput) {
      amountInput.value = isCovered ? "0.00" : remaining.toFixed(2);
      amountInput.readOnly = !state.allowPartialPayments || isCovered;
      updateUsdHint();
    }
  }

  function removePaymentMethod(id) {
    state.paymentList = state.paymentList.filter((item) => item.id !== id);
    renderSummaryAndInputs();
  }

  function validateInlineForm() {
    const methodHidden = document.getElementById("payment-method");
    const bankSelect = document.getElementById("payment-bank");
    const refInput = document.getElementById("payment-reference");
    const dateInput = document.getElementById("payment-date");
    const amountInput = document.getElementById("payment-amount");

    const methodCode = methodHidden ? methodHidden.value : "";
    if (!methodCode) {
      showSinglePaymentError("Debe seleccionar un método de pago.");
      return null;
    }
    const methodObj = getMethodObj(methodCode);

    const bankName = bankSelect ? bankSelect.value.trim() : "";
    if (methodObj && methodObj.bank_required && !bankName) {
      showSinglePaymentError("Debe seleccionar el banco destino para este método de pago.");
      return null;
    }

    const ref = refInput ? refInput.value.trim() : "";
    if (methodObj && methodObj.is_cash) {
      if (!/^[a-zA-Z0-9]{1,16}$/.test(ref)) {
        showSinglePaymentError(
          "Para pagos en efectivo, la referencia debe ser alfanumérica y de hasta 16 caracteres."
        );
        return null;
      }
    } else {
      if (!/^\d{6,20}$/.test(ref)) {
        showSinglePaymentError(
          "La referencia bancaria debe ser numérica y tener entre 6 y 20 dígitos."
        );
        return null;
      }
    }

    if (ref && state.paymentList.some((p) => p.reference.toUpperCase() === ref.toUpperCase())) {
      showSinglePaymentError(`La referencia '${ref}' ya fue añadida en este pago.`);
      return null;
    }

    const paymentDate = dateInput && dateInput.value ? dateInput.value : todayIso();
    const amountBs = round2(parseFloat(amountInput ? amountInput.value : "0"));
    if (!amountBs || amountBs <= 0) {
      showSinglePaymentError("El monto a pagar debe ser mayor a Bs. 0,00.");
      return null;
    }

    const remaining = getRemainingDebtBs();
    if (amountBs > remaining + 0.01) {
      showSinglePaymentError(
        `El monto ingresado (${formatBs(amountBs)}) excede el saldo pendiente (${formatBs(remaining)}).`
      );
      return null;
    }
    if (!state.allowPartialPayments && Math.abs(amountBs - remaining) > 0.01) {
      showSinglePaymentError("Los pagos parciales están deshabilitados. Debe cubrir el saldo completo.");
      return null;
    }

    return {
      id: Date.now() + Math.floor(Math.random() * 1000),
      payment_method: methodCode,
      method_label: methodObj ? methodObj.label : methodCode,
      bank_name: methodObj && methodObj.bank_required ? bankName : "",
      reference: ref,
      payment_date: paymentDate,
      amount_bs: amountBs,
    };
  }

  async function checkReferenceOnServer(ref) {
    if (!ref) return false;
    const resp = await fetch(`/invoices/payments/check-reference/?reference=${encodeURIComponent(ref)}`, {
      credentials: "same-origin",
    });
    if (!resp.ok) return false;
    const data = await resp.json();
    return Boolean(data.exists);
  }

  window.addPaymentMethod = async function () {
    if (getRemainingDebtBs() <= 0.009) return;
    const item = validateInlineForm();
    if (!item) return;

    if (item.reference) {
      try {
        const exists = await checkReferenceOnServer(item.reference);
        if (exists) {
          setInlineRefError(`La referencia '${item.reference}' ya está registrada en otro pago.`);
          showSinglePaymentError(
            `La referencia '${item.reference}' ya se encuentra registrada en otro pago.`
          );
          return;
        }
      } catch (e) {}
    }

    setInlineRefError("");
    state.paymentList.push(item);

    const refInput = document.getElementById("payment-reference");
    const bankSelect = document.getElementById("payment-bank");
    if (refInput) refInput.value = "";
    if (bankSelect) bankSelect.value = "";

    renderSummaryAndInputs();
  };

  window.submitPayment = async function () {
    if (state.isSubmitting || (!state.invoiceId && !state.quoteOnConfirm)) return;

    const remaining = getRemainingDebtBs();
    if (state.paymentList.length === 0) {
      const item = validateInlineForm();
      if (!item) return;
      if (item.reference) {
        try {
          const exists = await checkReferenceOnServer(item.reference);
          if (exists) {
            setInlineRefError(`La referencia '${item.reference}' ya está registrada en otro pago.`);
            showSinglePaymentError(
              `La referencia '${item.reference}' ya se encuentra registrada en otro pago.`
            );
            return;
          }
        } catch (e) {}
      }
      state.paymentList.push(item);
      renderSummaryAndInputs();
    } else if (remaining > 0.01) {
      const refVal = (document.getElementById("payment-reference")?.value || "").trim();
      const bankVal = (document.getElementById("payment-bank")?.value || "").trim();
      if (refVal || bankVal) {
        showSinglePaymentError(
          "Tiene datos ingresados en el formulario sin registrar. Haga clic en 'Registrar Pago' o limpie los campos antes de confirmar."
        );
        return;
      }
    }

    const note = (document.getElementById("payment-note")?.value || "").trim();
    const cleanPayments = state.paymentList.map((p) => ({
      payment_method: p.payment_method,
      bank_name: p.bank_name,
      reference: p.reference,
      payment_date: p.payment_date,
      amount_bs: p.amount_bs.toFixed(2),
    }));

    if (typeof state.quoteOnConfirm === "function") {
      const cb = state.quoteOnConfirm;
      window.closePaymentModal();
      cb({ payments: cleanPayments, note });
      return;
    }

    const btn = document.getElementById("btn-submit-payment");
    state.isSubmitting = true;
    if (btn) {
      btn.disabled = true;
      btn.classList.add("opacity-60", "cursor-not-allowed");
    }

    const payload = {
      payments: cleanPayments,
      note,
    };

    try {
      const resp = await fetch(`/invoices/${state.invoiceId}/process-payment/`, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": getCookie("csrftoken"),
        },
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      if (!resp.ok || !data.success) {
        showSinglePaymentError(data.error || "No se pudo procesar el pago.");
        return;
      }

      const formContainer = document.getElementById("payment-form-container");
      const successContainer = document.getElementById("payment-success-container");
      const successMsg = document.getElementById("success-invoice-msg");
      if (formContainer) formContainer.classList.add("hidden");
      if (successContainer) {
        successContainer.classList.remove("hidden");
        successContainer.classList.add("flex");
      }
      if (successMsg) {
        const rem = parseFloat(data.residual_bs) || 0;
        successMsg.textContent =
          rem <= 0.01
            ? `Factura ${data.invoice_number} pagada en su totalidad (${formatBs(data.paid_bs)}).`
            : `Abono registrado en ${data.invoice_number}. Pagado: ${formatBs(data.paid_bs)} • Saldo pendiente: ${formatBs(rem)}.`;
      }
    } catch (err) {
      showSinglePaymentError("Error de conexión al procesar el pago.");
    } finally {
      state.isSubmitting = false;
      if (btn) {
        btn.disabled = false;
        btn.classList.remove("opacity-60", "cursor-not-allowed");
      }
    }
  };

  window.handleSinglePaymentSuccessAccept = function () {
    window.closePaymentModal();
    window.location.reload();
  };

  window.closePaymentModal = function () {
    const modal = document.getElementById("payment-modal");
    const content = document.getElementById("payment-modal-content");
    if (!modal || !content) return;
    content.classList.remove("scale-100", "opacity-100");
    content.classList.add("scale-95", "opacity-0");
    setTimeout(() => {
      modal.classList.add("hidden");
    }, 200);
  };

  window.openSinglePaymentModalForQuote = function (config) {
    state.invoiceId = null;
    state.paymentList = [];
    state.isSubmitting = false;
    state.quoteOnConfirm = config.onConfirm || null;

    const formContainer = document.getElementById("payment-form-container");
    const successContainer = document.getElementById("payment-success-container");
    if (formContainer) formContainer.classList.remove("hidden");
    if (successContainer) {
      successContainer.classList.add("hidden");
      successContainer.classList.remove("flex");
    }

    const refInput = document.getElementById("payment-reference");
    const noteInput = document.getElementById("payment-note");
    const dateInput = document.getElementById("payment-date");
    if (refInput) refInput.value = "";
    if (noteInput) noteInput.value = "";
    if (dateInput) dateInput.value = todayIso();
    setInlineRefError("");

    const baseBs = parseFloat(config.baseTotalBs) || 0;
    const igtfPct = parseFloat(config.igtfRatePct) || 3;
    const defaultMethod = config.defaultMethod || "pago_movil";

    state.invoiceDetail = {
      payment_method: defaultMethod,
      base_total_bs: String(baseBs),
      igtf_rate_pct: String(igtfPct),
    };
    state.paymentMethods = config.paymentMethods || [];
    state.banks = config.banks || [];
    state.totalDebtBs = baseBs;
    state.historicalPaidBs = 0;
    state.exchangeRate = parseFloat(config.exchangeRate) || 1;
    state.allowPartialPayments = config.allowPartialPayments !== false;

    const subtitleEl = document.getElementById("payment-modal-subtitle");
    if (subtitleEl) {
      subtitleEl.textContent = config.subtitle || "Nueva Guía y Factura Fiscal";
    }

    populateSelects();
    onMethodChange();

    const modal = document.getElementById("payment-modal");
    const content = document.getElementById("payment-modal-content");
    if (modal && content) {
      modal.classList.remove("hidden");
      requestAnimationFrame(() => {
        content.classList.remove("scale-95", "opacity-0");
        content.classList.add("scale-100", "opacity-100");
      });
    }
  };

  window.openSinglePaymentModal = async function (invoiceId) {
    state.invoiceId = invoiceId;
    state.paymentList = [];
    state.isSubmitting = false;
    state.quoteOnConfirm = null;

    const formContainer = document.getElementById("payment-form-container");
    const successContainer = document.getElementById("payment-success-container");
    if (formContainer) formContainer.classList.remove("hidden");
    if (successContainer) {
      successContainer.classList.add("hidden");
      successContainer.classList.remove("flex");
    }

    const refInput = document.getElementById("payment-reference");
    const noteInput = document.getElementById("payment-note");
    const dateInput = document.getElementById("payment-date");
    if (refInput) refInput.value = "";
    if (noteInput) noteInput.value = "";
    if (dateInput) dateInput.value = todayIso();
    setInlineRefError("");

    try {
      const resp = await fetch(`/invoices/${invoiceId}/payment-info/`, {
        credentials: "same-origin",
      });
      const data = await resp.json();
      if (!resp.ok) {
        showSinglePaymentError(data.error || "No se pudo cargar la información de la factura.");
        return;
      }

      state.invoiceDetail = data;
      state.paymentMethods = data.payment_methods || [];
      state.banks = data.banks || [];
      state.totalDebtBs = parseFloat(data.total_bs) || 0;
      state.historicalPaidBs = parseFloat(data.paid_bs) || 0;
      state.exchangeRate = parseFloat(data.exchange_rate_value) || 1;
      state.allowPartialPayments = data.allow_partial_payments !== false;

      const subtitleEl = document.getElementById("payment-modal-subtitle");
      if (subtitleEl) {
        subtitleEl.textContent = `${data.invoice_number} • ${data.client_name}`;
      }

      populateSelects();
      onMethodChange();

      const modal = document.getElementById("payment-modal");
      const content = document.getElementById("payment-modal-content");
      if (modal && content) {
        modal.classList.remove("hidden");
        requestAnimationFrame(() => {
          content.classList.remove("scale-95", "opacity-0");
          content.classList.add("scale-100", "opacity-100");
        });
      }
    } catch (err) {
      showSinglePaymentError("Error de conexión al cargar la factura.");
    }
  };

  document.addEventListener("DOMContentLoaded", () => {
    const amountInput = document.getElementById("payment-amount");
    const refInput = document.getElementById("payment-reference");
    if (amountInput) {
      amountInput.addEventListener("input", updateUsdHint);
    }
    if (refInput) {
      refInput.addEventListener("blur", async () => {
        const ref = refInput.value.trim();
        if (!ref) {
          setInlineRefError("");
          return;
        }
        if (state.paymentList.some((p) => p.reference.toUpperCase() === ref.toUpperCase())) {
          setInlineRefError(`La referencia '${ref}' ya fue añadida en este pago.`);
          return;
        }
        try {
          const exists = await checkReferenceOnServer(ref);
          if (exists) {
            setInlineRefError(`La referencia '${ref}' ya está registrada en otro pago.`);
          } else {
            setInlineRefError("");
          }
        } catch (e) {}
      });
    }
  });
})();
