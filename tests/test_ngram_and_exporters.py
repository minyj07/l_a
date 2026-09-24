import csv
import json

from nuriguard.core.models import Target, TargetKind
from nuriguard.exporters import export_results
from nuriguard.ml.ngram_model import NgramLogReg, split_chunks
from nuriguard.ml.train import train_ngram

from .conftest import DEMO


def test_ngram_train_predict_roundtrip(tmp_path):
    pos = ["바카라사이트 가입코드 777", "안전놀이터 먹튀검증 텔레그램", "무직자대출 당일 급전"] * 4
    neg = ["채용 공고 안내", "문화축제 개최 안내", "불법도박 예방 교육 안내"] * 4
    m = NgramLogReg(dim=1 << 14)
    m.fit(pos + neg, [1] * len(pos) + [0] * len(neg), epochs=150)
    assert m.predict_proba("바카라사이트 가입 문의") > 0.5 > m.predict_proba("공지사항 안내")
    p = m.save(tmp_path / "m.npz")
    m2 = NgramLogReg.load(p)
    assert abs(m2.predict_proba("바카라사이트") - m.predict_proba("바카라사이트")) < 1e-2
    long = "공지사항 안내입니다.\n" * 200 + "바카라사이트 가입코드 777\n" + "민원 안내\n" * 200
    score, chunk = m2.predict_chunks(long)
    assert score > 0.5 and "바카라" in chunk
    assert all(len(c) <= 240 for c in split_chunks(long))


def test_train_from_dataset(config, tmp_path):
    res = train_ngram(DEMO, config, out_path=tmp_path / "ngram.npz", epochs=80)
    assert res["n_train"] >= 15 and (tmp_path / "ngram.npz").exists()


def test_exporters(engine, tmp_path):
    summary = engine.scan([str(DEMO / "pages" / "pos_board_post.html"), str(DEMO / "pages" / "neg_notice.html")])
    for ext in ("csv", "xlsx", "json", "html"):
        out = export_results(summary.results, tmp_path / f"r.{ext}")
        assert out.exists() and out.stat().st_size > 100
    rows = list(csv.reader(open(tmp_path / "r.csv", encoding="utf-8-sig")))
    assert rows[0][1] == "판정" and len(rows) == 3
    data = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert data["summary"]["total"] == 2
