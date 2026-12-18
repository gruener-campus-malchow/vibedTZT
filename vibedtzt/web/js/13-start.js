"use strict";
// ------------------------------------------------------------- Start

(async () => {
  try {
    const me = await api("GET", "/api/me");
    if (me.logged_in) await start();
    else {
      showLogin();
      if (!me.password_set) $("#login-error").textContent = "Auf dem Server ist noch kein Passwort gesetzt (python -m vibedtzt --set-password).";
    }
  } catch (e) {
    showLogin();
    $("#login-error").textContent = "Server nicht erreichbar.";
  }
})();
