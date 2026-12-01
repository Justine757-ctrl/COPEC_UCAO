// Scripts simples et facultatifs pour l'interface COPEC-UCAO

document.addEventListener("DOMContentLoaded", function () {
  var toggleBtn = document.getElementById("menu-toggle");
  var sidebar = document.getElementById("sidebar");
  if (toggleBtn && sidebar) {
    toggleBtn.addEventListener("click", function () {
      sidebar.classList.toggle("open");
    });
  }

  // Protection simple contre le double-clic sur les formulaires financiers
  document.querySelectorAll("form").forEach(function (form) {
    form.addEventListener("submit", function () {
      var btn = form.querySelector("button[type='submit']");
      if (btn && !btn.dataset.allowMulti) {
        btn.disabled = true;
        setTimeout(function () {
          btn.disabled = false;
        }, 3000);
      }
    });
  });
});
