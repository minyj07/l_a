// '더보기' 버튼(이벤트 리스너)으로 다음 글 목록을 불러와 끝에 붙임 (다음 글은 이 버튼으로만 찾을 수 있음)
(function () {
  var btn = document.getElementById('gallery-more');
  var list = document.getElementById('gallery-list');
  if (!btn || !list) return;
  var page = 1;
  btn.addEventListener('click', function () {
    page += 1;
    fetch('/api/gallery?page=' + page)
      .then(function (r) { return r.ok ? r.json() : { items: [], more: false }; })
      .then(function (data) {
        (data.items || []).forEach(function (it) {
          var li = document.createElement('li');
          li.className = 'item';
          var a = document.createElement('a');
          a.href = '/board/view?id=' + it.id;
          a.textContent = it.title;
          li.appendChild(a);
          list.appendChild(li);
        });
        if (!data.more) btn.style.display = 'none';
      });
  });
})();
