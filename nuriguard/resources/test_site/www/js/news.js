// 페이지 번호(주소 없는 링크, 이벤트 위임)를 누르면 AJAX 로 목록을 통째로 바꿈 (2쪽 글은 이 방법으로만 찾을 수 있음)
(function () {
  var rows = document.getElementById('news-rows');
  var paging = document.getElementById('news-paging');
  if (!rows || !paging) return;
  paging.addEventListener('click', function (ev) {
    var a = ev.target.closest('a[data-page]');
    if (!a) return;
    ev.preventDefault();
    fetch('/api/news?page=' + a.getAttribute('data-page'))
      .then(function (r) { return r.ok ? r.json() : { items: [] }; })
      .then(function (data) {
        rows.innerHTML = '';
        (data.items || []).forEach(function (it) {
          var tr = document.createElement('tr');
          var no = document.createElement('td');
          no.textContent = it.no;
          var td = document.createElement('td');
          td.className = 'title';
          var link = document.createElement('a');
          link.href = '/board/view?id=' + it.id;
          link.textContent = it.title;
          td.appendChild(link);
          tr.appendChild(no);
          tr.appendChild(td);
          rows.appendChild(tr);
        });
      });
  });
})();
