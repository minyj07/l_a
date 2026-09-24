from nuriguard.core.textnorm import compact, compose_jamo, deleet, normalize, prepare


def test_jamo_and_lookalikes():
    assert prepare("ㅋr지노 사이트")[0] == "카지노 사이트"
    assert prepare("ㅂㅏㅋㅏㄹㅏ")[0] == "바카라"
    assert prepare("ㅁㅓㄱㅌㅟ검증")[0] == "먹튀검증"
    assert prepare("카ㅈ1노")[0] == "카지노"
    # 일반적인 자음 반복은 그대로
    assert prepare("ㅋㅋㅋ 좋아요")[0] == "ㅋㅋㅋ 좋아요"


def test_symbols_fullwidth_zero_width_homoglyph():
    assert prepare("카.지.노")[1].text == "카지노"
    assert normalize("ＣＡＳＩＮＯ") == "casino"
    assert prepare("안​전​놀​이​터")[0] == "안전놀이터"
    assert normalize("саsinо") == "casino"  # 키릴 문자 а, о
    assert deleet(compact("c4sin0").text) == "casino"


def test_compact_maps_back_to_source():
    norm, comp = prepare("공지 안내 카 지 노 사이트 추천")
    i = comp.text.find("카지노")
    s, e = comp.span_to_source(i, i + 3)
    assert norm[s:e].replace(" ", "") == "카지노"


def test_compose_jamo_final_consonant():
    assert compose_jamo("ㅁㅓㄱ") == "먹"
