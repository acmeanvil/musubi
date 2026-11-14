from musubi.kicad.sexpr import Sym, dumps, parse


def test_round_trip_keeps_kinds_and_escapes():
    text = r'(a (b "x \"y\"" 1.27 yes) (c "multi\nline") "")'
    node = parse(text)
    assert node[0] == Sym("a")
    assert isinstance(node[1][1], str) and not isinstance(node[1][1], Sym)
    assert node[1][1] == 'x "y"'
    assert isinstance(node[1][2], Sym)
    assert node[2][1] == "multi\nline"
    assert parse(dumps(node)) == node


def test_parse_stops_after_first_expression():
    assert parse("(x 1)\n)") == [Sym("x"), Sym("1")]
