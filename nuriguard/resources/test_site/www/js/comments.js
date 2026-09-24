(function () {
  var list = document.getElementById('cmt-list');
  if (!list) return;
  fetch('/api/comments?id=' + list.getAttribute('data-post'))
    .then(function (r) { return r.json(); })
    .then(function (items) {
      items.forEach(function (c) {
        var li = document.createElement('li');
        li.className = 'cmt' + (c.cls ? ' ' + c.cls : '');
        var nick = document.createElement('span');
        nick.className = 'nick';
        nick.textContent = c.nick;
        var p = document.createElement('p');
        p.className = 'cmt-text';
        p.textContent = c.text;
        li.appendChild(nick);
        li.appendChild(p);
        list.appendChild(li);
      });
    });
})();
