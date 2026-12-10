(() => {
  const navBtns = document.querySelectorAll("[data-tab]");
  const panels = document.querySelectorAll(".tab-panel");

  function switchTab(tabId) {
    navBtns.forEach((b) => b.classList.toggle("active", b.dataset.tab === tabId));
    panels.forEach((p) => p.classList.toggle("active", p.id === `tab-${tabId}`));
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  navBtns.forEach((btn) => btn.addEventListener("click", () => switchTab(btn.dataset.tab)));
  document.querySelectorAll("[data-tab-jump]").forEach((btn) =>
    btn.addEventListener("click", () => switchTab(btn.dataset.tabJump))
  );
  document.querySelectorAll("[data-tab-link]").forEach((link) =>
    link.addEventListener("click", (e) => {
      e.preventDefault();
      switchTab(link.dataset.tabLink);
    })
  );

  // Docs sidebar navigation
  const docLinks = document.querySelectorAll("[data-doc]");
  const docArticles = document.querySelectorAll(".doc-article");
  docLinks.forEach((link) => {
    link.addEventListener("click", () => {
      const target = link.dataset.doc;
      docLinks.forEach((l) => l.classList.toggle("active", l.dataset.doc === target));
      docArticles.forEach((a) => a.classList.toggle("active", a.id === `doc-${target}`));
    });
  });

  // Copy buttons
  document.querySelectorAll(".copy-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await navigator.clipboard.writeText(btn.dataset.copy || "");
      const old = btn.textContent;
      btn.textContent = "Copied!";
      setTimeout(() => (btn.textContent = old), 1400);
    });
  });

  // Presentation slide deck
  const slides = Array.from(document.querySelectorAll("#slides-viewport .slide"));
  const thumbs = Array.from(document.querySelectorAll("#slide-thumbs .thumb"));
  const counter = document.getElementById("slide-counter");
  const prevBtn = document.getElementById("prev-slide");
  const nextBtn = document.getElementById("next-slide");
  const fsBtn = document.getElementById("fullscreen-deck");
  const deckShell = document.getElementById("deck-shell");
  let idx = 0;

  function renderSlide(nextIdx) {
    idx = Math.max(0, Math.min(slides.length - 1, nextIdx));
    slides.forEach((s, i) => s.classList.toggle("active", i === idx));
    thumbs.forEach((t, i) => t.classList.toggle("active", i === idx));
    counter.textContent = `${idx + 1} / ${slides.length}`;
    prevBtn.disabled = idx === 0;
    nextBtn.disabled = idx === slides.length - 1;
  }

  prevBtn.addEventListener("click", () => renderSlide(idx - 1));
  nextBtn.addEventListener("click", () => renderSlide(idx + 1));
  thumbs.forEach((t) => t.addEventListener("click", () => renderSlide(Number(t.dataset.slide))));

  document.addEventListener("keydown", (e) => {
    const deckActive = document.getElementById("tab-deck").classList.contains("active");
    if (!deckActive) return;
    if (e.key === "ArrowRight" || e.key === " ") {
      e.preventDefault();
      renderSlide(idx + 1);
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      renderSlide(idx - 1);
    }
  });

  fsBtn.addEventListener("click", () => {
    if (!document.fullscreenElement) {
      deckShell.requestFullscreen?.();
    } else {
      document.exitFullscreen?.();
    }
  });

  renderSlide(0);
})();
