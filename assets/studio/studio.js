/* Continuity between Streamlit reruns: the opening, page turns and review decisions. */
(() => {
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  const easeOut = "cubic-bezier(.2, .8, .2, 1)";
  const pageSelector = '[data-testid="stMain"] [class*="st-key-page-"]';
  const pageName = element => [...element.classList].find(name => name.startsWith("st-key-page-"));
  const root = document.documentElement;
  let boot = document.getElementById("ez-boot");
  let shown = null;
  let decided = null;
  let panel = null;
  let pageLeft = 0;

  function opened() {
    // Once only: adding a class the element already has still notifies the observer below.
    boot?.classList.add("is-done");
    boot = null;
  }

  function settle() {
    delete root.dataset.ezTurning;
    // A card that is still here after its decision was not saved, or now holds the next clip.
    if (decided?.answered) {
      const {card, leaving} = decided;
      decided = null;
      leaving.cancel();
      if (card.isConnected) card.animate([{opacity: 0, transform: "translateY(10px)"}, {opacity: 1, transform: "none"}],
                                         {duration: 300, easing: easeOut});
    }
  }

  function markPage(button) {
    const navigation = document.querySelector(".st-key-studio-navigation");
    if (!navigation || !button) return;
    const top = `${button.getBoundingClientRect().top - navigation.getBoundingClientRect().top}px`;
    if (root.style.getPropertyValue("--nav-y") === top) return;
    root.style.setProperty("--nav-y", top);
    root.style.setProperty("--nav-shown", "1");
  }

  // The page takes its new width in one step, then glides from where it was while the side panel slides.
  function movePage() {
    const collapsed = document.querySelector('[data-testid="stSidebar"]')?.dataset.collapsed;
    const content = document.querySelector('[data-testid="stMainBlockContainer"]');
    if (!collapsed || !content) return;
    // offsetLeft ignores transforms, so a glide still under way does not disturb the measurement.
    let left = parseFloat(getComputedStyle(content).paddingLeft);
    for (let box = content; box; box = box.offsetParent) left += box.offsetLeft;
    const shift = pageLeft - left;
    const moved = panel !== null && panel !== collapsed;
    panel = collapsed;
    pageLeft = left;
    if (!moved || !shift || innerWidth < 768 || still.matches) return;
    const underway = new DOMMatrix(getComputedStyle(content).transform).m41;
    content.animate([{transform: `translateX(${shift + underway}px)`}, {transform: "none"}],
                    {duration: 340, easing: "cubic-bezier(.32, .72, 0, 1)"});
  }

  function markChoices() {
    for (const group of document.querySelectorAll('[data-testid="stRadioGroup"][data-orientation="horizontal"]')) {
      const picked = group.querySelector(":scope > [data-selected]");
      if (!picked) continue;
      const place = {x: picked.offsetLeft, y: picked.offsetTop, w: picked.offsetWidth, h: picked.offsetHeight};
      for (const [side, value] of Object.entries(place)) group.style.setProperty(`--pick-${side}`, `${value}px`);
      // The first placement is immediate. Later ones slide.
      if (!group.dataset.placed) requestAnimationFrame(() => requestAnimationFrame(() => { group.dataset.placed = "true"; }));
    }
  }

  function check() {
    movePage();
    markChoices();
    const app = document.querySelector('[data-testid="stApp"]');
    const running = app?.dataset.testScriptState === "running";
    const page = document.querySelector(pageSelector);
    const name = page && pageName(page);
    if (running && decided) decided.answered = true;
    if (!("ezLeaving" in root.dataset)) markPage(document.querySelector('[class*="st-key-nav-"] [data-testid="stBaseButton-primary"]'));
    if (name && name !== shown) {
      const first = shown === null;
      shown = name;
      delete root.dataset.ezLeaving;
      opened();
      if (running) root.dataset.ezTurning = "";
      if (!first) document.querySelector('[data-testid="stMain"]').scrollTo({top: 0, behavior: "instant"});
      if (!still.matches) page.animate([{opacity: 0, transform: "translateY(12px)"}, {opacity: 1, transform: "none"}],
                                       {duration: first ? 520 : 340, easing: easeOut});
    }
    // Pages without a page container, such as the sign-in notice, also end the opening.
    if (app?.dataset.testScriptState === "notRunning") {
      if (document.querySelector('[data-testid="stMainBlockContainer"] h1')) opened();
      settle();
    }
  }

  document.addEventListener("click", event => {
    const button = event.target.closest('[class*="st-key-nav-"] button');
    if (!button) return;
    markPage(button);
    if (button.dataset.testid !== "stBaseButton-primary") root.dataset.ezLeaving = "";
    if (innerWidth < 768) document.querySelector('[data-testid="stSidebarCollapseButton"] button')?.click();
  });

  // Send the card off as soon as it is decided, rather than after the server answers.
  document.addEventListener("click", event => {
    const choice = event.target.closest('[class*="st-key-approve-"] button, [class*="st-key-reject-"] button');
    const card = choice?.closest('[class*="st-key-card-clip-"]');
    if (!card || still.matches || decided || !card.closest(".st-key-page-waiting")) return;
    const approved = Boolean(choice.closest('[class*="st-key-approve-"]'));
    if (approved && !card.querySelector("textarea")?.value.trim()) return;
    card.querySelector("video")?.pause();
    decided = {card, leaving: card.animate(
      [{opacity: 1, transform: "none"}, {opacity: 0, transform: `translateX(${approved ? 36 : -36}px) scale(.97)`}],
      {duration: 260, easing: "cubic-bezier(.5, 0, .8, .4)", fill: "forwards"},
    )};
    // The rerun normally clears this. Restore the card if no answer arrives.
    const pending = decided;
    setTimeout(() => {
      if (decided !== pending) return;
      decided.answered = true;
      settle();
    }, 5000);
  });

  let scheduled = false;
  new MutationObserver(() => {
    if (scheduled) return;
    scheduled = true;
    requestAnimationFrame(() => {
      scheduled = false;
      check();
    });
  }).observe(root, {
    childList: true, subtree: true, attributes: true, attributeFilter: ["class", "data-collapsed", "data-selected", "data-test-script-state"],
  });
  addEventListener("resize", check);
  check();
})();
