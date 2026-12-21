/* TV photo audio app - optional login with the NAS account. Plain ES2017. */
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  setLang("cs");

  fetch("api/settings", { cache: "no-store", credentials: "same-origin" })
    .then(function (r) { return r.json(); })
    .then(function (s) {
      setLang(s.lang);
      if (s.user) {
        $("who").textContent = t("loggedInAs", { u: s.user });
        $("loggedIn").hidden = false;
        $("logoutBtn").focus();
      } else {
        $("form").hidden = false;
        $("user").focus();
      }
    });

  $("logoutBtn").addEventListener("click", function () {
    fetch("api/logout", { method: "POST", credentials: "same-origin" })
      .then(function () { location.href = "./"; });
  });

  $("form").addEventListener("submit", function (e) {
    e.preventDefault();
    $("err").textContent = "";
    $("loginBtn").disabled = true;
    fetch("api/login", {
      method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user: $("user").value, password: $("pass").value })
    }).then(function (r) {
      if (r.ok) { location.href = "./"; return; }
      return r.json().then(function (j) {
        var msg = { "2fa": "login2fa", "nas unreachable": "loginNasDown" }[j.error] || "loginWrong";
        $("err").textContent = t(msg);
        $("pass").value = "";
        $("loginBtn").disabled = false;
      });
    }).catch(function () { $("err").textContent = t("loginNasDown"); $("loginBtn").disabled = false; });
  });
})();
