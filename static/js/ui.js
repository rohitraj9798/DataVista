(() => {
  const root = document.documentElement;
  const motionOff = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const setTheme = (theme) => {
    root.dataset.theme = theme;
    try {
      localStorage.setItem("datavista-theme", theme);
    } catch (error) {
      console.warn("Theme preference could not be saved.", error);
    }

    document.querySelectorAll(".theme-toggle").forEach((button) => {
      const iconName = theme === "dark" ? "sun" : "moon";
      button.setAttribute("aria-label", `Switch to ${theme === "dark" ? "light" : "dark"} theme`);
      button.innerHTML = `<i data-lucide="${iconName}"></i>`;
    });
    window.lucide?.createIcons();
  };

  let savedTheme = "dark";
  try {
    savedTheme = localStorage.getItem("datavista-theme") || "dark";
  } catch (error) {
    console.warn("Saved theme preference could not be read.", error);
  }
  setTheme(savedTheme);

  document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
    button.addEventListener("click", () => {
      setTheme(root.dataset.theme === "dark" ? "light" : "dark");
    });
  });

  const dashboardShell = document.querySelector(".dashboard-shell");
  const menuButton = document.querySelector("[data-sidebar-toggle]");
  const closeSidebar = () => {
    dashboardShell?.classList.remove("sidebar-open");
    menuButton?.setAttribute("aria-expanded", "false");
  };
  menuButton?.addEventListener("click", () => {
    const open = dashboardShell.classList.toggle("sidebar-open");
    menuButton.setAttribute("aria-expanded", String(open));
  });
  document.querySelector("[data-sidebar-close]")?.addEventListener("click", closeSidebar);
  document.querySelectorAll(".side-nav a").forEach((link) => {
    link.addEventListener("click", closeSidebar);
  });

  const marketingNav = document.querySelector(".marketing-nav");
  const marketingToggle = document.querySelector("[data-marketing-toggle]");
  marketingToggle?.addEventListener("click", () => {
    const open = marketingNav.classList.toggle("menu-open");
    marketingToggle.setAttribute("aria-expanded", String(open));
    marketingToggle.setAttribute("aria-label", open ? "Close menu" : "Open menu");
    marketingToggle.innerHTML = `<i data-lucide="${open ? "x" : "menu"}"></i>`;
    window.lucide?.createIcons();
  });
  marketingNav?.querySelectorAll(".marketing-links a").forEach((link) => {
    link.addEventListener("click", () => {
      marketingNav.classList.remove("menu-open");
      marketingToggle?.setAttribute("aria-expanded", "false");
      marketingToggle?.setAttribute("aria-label", "Open menu");
      if (marketingToggle) marketingToggle.innerHTML = '<i data-lucide="menu"></i>';
      window.lucide?.createIcons();
    });
  });

  document.querySelectorAll("[data-open-modal]").forEach((button) => {
    button.addEventListener("click", () => {
      const dialog = document.getElementById(button.dataset.openModal);
      if (dialog instanceof HTMLDialogElement && !dialog.open) {
        dialog.showModal();
      }
    });
  });
  document.querySelectorAll("[data-close-modal]").forEach((button) => {
    button.addEventListener("click", () => button.closest("dialog")?.close());
  });
  document.querySelectorAll("dialog").forEach((dialog) => {
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
  });

  window.lucide?.createIcons();
  if (window.gsap && !motionOff) {
    const revealElements = document.querySelectorAll(".reveal");
    const authCard = document.querySelector(".auth-card");
    if (revealElements.length) {
      gsap.from(revealElements, { y: 18, opacity: 0, duration: 0.7, stagger: 0.08, ease: "power2.out" });
    }
    if (authCard) {
      gsap.from(authCard, { y: 12, opacity: 0, duration: 0.6, ease: "power2.out" });
    }
  } else {
    document.querySelectorAll(".reveal, .auth-card").forEach((element) => {
      element.classList.add("page-enter");
    });
  }
})();
