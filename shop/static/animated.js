// Custom shipping dropdown for version B.
// Planted bug: it only reacts to mouse clicks. Keyboard users can focus it but can't open it or choose an option.
(function () {
  var dd = document.getElementById('ship-dd');
  if (!dd) return;
  var list = dd.querySelector('.dd-list');
  var current = dd.querySelector('.dd-current');
  var value = document.getElementById('ship-value');

  dd.addEventListener('click', function (e) {
    var item = e.target.closest('li');
    if (item) {
      value.value = item.dataset.value;
      current.textContent = item.textContent;
      list.hidden = true;
      dd.classList.remove('bad');
      return;
    }
    list.hidden = !list.hidden;
  });
})();
