/* SmartTrack — Interactive UI, Animations & Analytics */
document.addEventListener("DOMContentLoaded", () => {
    const prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    // 1. Render Lucide icons safely
    if (window.lucide && typeof window.lucide.createIcons === "function") {
        window.lucide.createIcons();
    }

    // 2. Toast dismissal & auto-hide
    document.querySelectorAll(".toast").forEach((toast, idx) => {
        const closeBtn = toast.querySelector(".toast__close");
        const dismiss = () => {
            toast.classList.add("is-hiding");
            setTimeout(() => toast.remove(), 320);
        };
        if (closeBtn) closeBtn.addEventListener("click", dismiss);
        setTimeout(dismiss, 4600 + idx * 600);
    });

    // 3. Button ripple effect
    document.addEventListener("click", (e) => {
        const btn = e.target.closest(".ripple");
        if (!btn || prefersReducedMotion) return;
        const rect = btn.getBoundingClientRect();
        const circle = document.createElement("span");
        const size = Math.max(rect.width, rect.height);
        circle.className = "ripple-effect";
        circle.style.width = circle.style.height = `${size}px`;
        circle.style.left = `${e.clientX - rect.left - size / 2}px`;
        circle.style.top = `${e.clientY - rect.top - size / 2}px`;
        btn.appendChild(circle);
        setTimeout(() => circle.remove(), 620);
    });

    // 4. Show / Hide Password toggle
    document.querySelectorAll(".pw-toggle").forEach((toggle) => {
        toggle.addEventListener("click", () => {
            const targetId = toggle.getAttribute("data-target");
            const input = document.getElementById(targetId);
            if (!input) return;
            const isHidden = input.type === "password";
            input.type = isHidden ? "text" : "password";
            toggle.setAttribute("aria-label", isHidden ? "Hide password" : "Show password");
            toggle.innerHTML = `<i data-lucide="${isHidden ? "eye-off" : "eye"}"></i>`;
            if (window.lucide) window.lucide.createIcons();
        });
    });

    // 5. Mobile sidebar toggle
    const menuToggle = document.getElementById("menuToggle");
    const sidebar = document.getElementById("sidebar");
    if (menuToggle && sidebar) {
        menuToggle.addEventListener("click", () => sidebar.classList.toggle("is-open"));
        document.addEventListener("click", (e) => {
            if (
                sidebar.classList.contains("is-open") &&
                !sidebar.contains(e.target) &&
                !menuToggle.contains(e.target)
            ) {
                sidebar.classList.remove("is-open");
            }
        });
    }

    // 6. Scroll reveal observer for landing page
    const reveals = document.querySelectorAll(".reveal");
    if (reveals.length) {
        if (prefersReducedMotion || !("IntersectionObserver" in window)) {
            reveals.forEach((el) => el.classList.add("is-visible"));
        } else {
            const io = new IntersectionObserver(
                (entries) => {
                    entries.forEach((entry) => {
                        if (entry.isIntersecting) {
                            entry.target.classList.add("is-visible");
                            io.unobserve(entry.target);
                        }
                    });
                },
                { threshold: 0.14 }
            );
            reveals.forEach((el) => io.observe(el));
        }
    }

    // 7. Animated KPI counter
    if (!prefersReducedMotion) {
        document.querySelectorAll("[data-count]").forEach((el) => {
            const raw = parseFloat(el.getAttribute("data-count"));
            if (Number.isNaN(raw)) return;
            const decimals = parseInt(el.getAttribute("data-decimals") || "0", 10);
            const prefix = el.getAttribute("data-prefix") || "";
            const duration = 700;
            const start = performance.now();

            const tick = (now) => {
                const progress = Math.min(1, (now - start) / duration);
                const eased = 1 - Math.pow(1 - progress, 3);
                const current = raw * eased;
                el.textContent = `${prefix}${current.toLocaleString("en-IN", {
                    minimumFractionDigits: decimals,
                    maximumFractionDigits: decimals,
                })}`;
                if (progress < 1) requestAnimationFrame(tick);
            };
            requestAnimationFrame(tick);
        });
    }

    // 8. Live form total preview calculation
    const wireLiveCalc = (previewId) => {
        const badge = document.getElementById(previewId);
        const qtyInput = document.querySelector(`[data-calc-qty="${previewId}"]`);
        const priceInput = document.querySelector(`[data-calc-price="${previewId}"]`);
        if (!badge || !qtyInput || !priceInput) return;
        const label = badge.textContent.split(":")[0] || "Total";
        const update = () => {
            const qty = parseFloat(qtyInput.value) || 0;
            const price = parseFloat(priceInput.value) || 0;
            const total = qty * price;
            badge.textContent = `${label}: ₹${total.toLocaleString("en-IN", {
                minimumFractionDigits: 2,
                maximumFractionDigits: 2,
            })}`;
        };
        qtyInput.addEventListener("input", update);
        priceInput.addEventListener("input", update);
    };
    wireLiveCalc("shopPreview");
    wireLiveCalc("studentPreview");

    // 9. Confirmation prompts for delete forms
    document.querySelectorAll("form[data-confirm]").forEach((form) => {
        form.addEventListener("submit", (e) => {
            const msg = form.getAttribute("data-confirm");
            if (msg && !window.confirm(msg)) {
                e.preventDefault();
            }
        });
    });

    // 10. Edit Modals (Shop Product & Student Expense)
    const openModal = (modal) => {
        if (!modal) return;
        modal.classList.add("is-open");
        modal.setAttribute("aria-hidden", "false");
    };
    const closeModal = (modal) => {
        if (!modal) return;
        modal.classList.remove("is-open");
        modal.setAttribute("aria-hidden", "true");
    };

    document.querySelectorAll("[data-close-modal]").forEach((btn) => {
        btn.addEventListener("click", () => {
            closeModal(btn.closest(".modal"));
        });
    });

    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
            document.querySelectorAll(".modal.is-open").forEach(closeModal);
        }
    });

    // Shop product edit button
    const editProdModal = document.getElementById("editProductModal");
    document.querySelectorAll("[data-edit-product]").forEach((btn) => {
        btn.addEventListener("click", () => {
            const form = document.getElementById("editProductForm");
            if (!form) return;
            form.action = btn.getAttribute("data-action");
            document.getElementById("edit_prod_name").value = btn.getAttribute("data-name") || "";
            document.getElementById("edit_prod_qty").value = btn.getAttribute("data-qty") || "0";
            document.getElementById("edit_prod_price").value = btn.getAttribute("data-price") || "0.00";
            document.getElementById("edit_prod_thresh").value = btn.getAttribute("data-threshold") || "10";
            document.getElementById("edit_prod_note").value = "";
            openModal(editProdModal);
        });
    });

    // Student expense edit button
    const editExpModal = document.getElementById("editExpenseModal");
    document.querySelectorAll("[data-edit-expense]").forEach((btn) => {
        btn.addEventListener("click", () => {
            const form = document.getElementById("editExpenseForm");
            if (!form) return;
            form.action = btn.getAttribute("data-action");
            document.getElementById("edit_exp_item").value = btn.getAttribute("data-item") || "";
            document.getElementById("edit_exp_qty").value = btn.getAttribute("data-qty") || "1";
            document.getElementById("edit_exp_price").value = btn.getAttribute("data-price") || "0.00";
            document.getElementById("edit_exp_cat").value = btn.getAttribute("data-category") || "General";
            document.getElementById("edit_exp_date").value = btn.getAttribute("data-date") || "";
            openModal(editExpModal);
        });
    });

    // 11. Student Expense Charts (Chart.js)
    const chartDataEl = document.getElementById("studentChartData");
    if (chartDataEl && window.Chart) {
        let payload = {};
        try {
            payload = JSON.parse(chartDataEl.textContent || "{}");
        } catch {
            payload = {};
        }

        const trendCanvas = document.getElementById("dailySpendChart");
        if (trendCanvas && Array.isArray(payload.days)) {
            const ctx = trendCanvas.getContext("2d");
            const grad = ctx.createLinearGradient(0, 0, 0, 240);
            grad.addColorStop(0, "rgba(249, 115, 22, 0.35)");
            grad.addColorStop(1, "rgba(249, 115, 22, 0.02)");

            new window.Chart(ctx, {
                type: "line",
                data: {
                    labels: payload.days,
                    datasets: [
                        {
                            label: "Spent (₹)",
                            data: payload.dayTotals || [],
                            borderColor: "#ea580c",
                            backgroundColor: grad,
                            borderWidth: 3,
                            fill: true,
                            tension: 0.38,
                            pointBackgroundColor: "#ffffff",
                            pointBorderColor: "#ea580c",
                            pointBorderWidth: 2.5,
                            pointRadius: 4,
                            pointHoverRadius: 6,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: { display: false },
                        tooltip: {
                            backgroundColor: "#0f172a",
                            padding: 12,
                            cornerRadius: 10,
                            callbacks: {
                                label: (c) => ` ₹${Number(c.parsed.y || 0).toFixed(2)}`,
                            },
                        },
                    },
                    scales: {
                        x: {
                            grid: { display: false },
                            ticks: { color: "#64748b", font: { weight: 600 } },
                        },
                        y: {
                            beginAtZero: true,
                            grid: { color: "rgba(148, 163, 184, 0.16)" },
                            ticks: {
                                color: "#64748b",
                                callback: (v) => `₹${v}`,
                            },
                        },
                    },
                },
            });
        }

        const catCanvas = document.getElementById("categoryChart");
        if (catCanvas && Array.isArray(payload.categories) && payload.categories.length) {
            new window.Chart(catCanvas.getContext("2d"), {
                type: "doughnut",
                data: {
                    labels: payload.categories,
                    datasets: [
                        {
                            data: payload.catTotals || [],
                            backgroundColor: [
                                "#ea580c",
                                "#f59e0b",
                                "#fb7185",
                                "#8b5cf6",
                                "#0ea5e9",
                                "#10b981",
                                "#6366f1",
                                "#94a3b8",
                            ],
                            borderWidth: 2,
                            borderColor: "#ffffff",
                            hoverOffset: 8,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    cutout: "66%",
                    plugins: {
                        legend: {
                            position: "bottom",
                            labels: {
                                boxWidth: 12,
                                padding: 14,
                                color: "#334155",
                                font: { size: 12, weight: 600 },
                            },
                        },
                        tooltip: {
                            backgroundColor: "#0f172a",
                            padding: 12,
                            cornerRadius: 10,
                            callbacks: {
                                label: (c) => ` ${c.label}: ₹${Number(c.parsed || 0).toFixed(2)}`,
                            },
                        },
                    },
                },
            });
        }
    }
});
