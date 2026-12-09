"use strict";
(() => {
  const query = new URLSearchParams(location.search);
  const state = query.get("state") || "";
  const match = /^ezp1[.](\d{4,5})[.]([A-Za-z0-9_-]{43})$/.exec(state);
  const code = query.get("code") || "";
  const failed = query.has("error");
  const port = match ? Number(match[1]) : 0;
  if (!match || port < 1024 || port > 65535 ||
      (!failed && (!code || code.length > 4096))) {
    document.getElementById("status").textContent = "This connection expired or is invalid. Open EZProp and try again.";
    history.replaceState(null, "", location.pathname);
    return;
  }
  const next = new URL("http://localhost:" + port + "/buffer/callback");
  next.searchParams.set("state", state);
  if (failed) next.searchParams.set("error", "access_denied");
  else next.searchParams.set("code", code);
  history.replaceState(null, "", location.pathname);
  location.replace(next.href);
})();
