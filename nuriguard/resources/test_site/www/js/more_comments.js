// '댓글 더보기' 버튼(이벤트 리스너)으로 다음 댓글을 불러와 목록 끝에 붙임
(function () {
  var btn = document.getElementById('cmt-more');
  var list = document.getElementById('cmt-list');
  if (!btn || !list) return;
  var page = 1;
  btn.addEventListener('click', function () {
    page += 1;
    fetch('/api/comments?id=' + list.getAttribute('data-post') + '&page=' + page)
      .then(function (r) { return r.ok ? r.json() : { items: [], more: false }; })
      .then(function (data) {
        (data.items || []).forEach(function (c) {
          var li = document.createElement('li');
          li.className = 'cmt';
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
        if (!data.more) btn.style.display = 'none';
      });
  });
})();
