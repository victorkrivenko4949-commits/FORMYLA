"""OCR on local printed conditions. No network services or student uploads."""
from pathlib import Path

import pytest

from geoexact import printed_ocr as ocr

SCANS = Path(__file__).resolve().parents[1] / "static/olymp_figures/v6"


@pytest.mark.parametrize("filename,angles", [
    ("221c3359292d1c03366f04cb.png", ["BQH", "CPH"]),
    ("1d008df6992852c9621711d3.png", ["A", "ADB"]),
    ("3418800db3bf78460b9ab361.png", ["BAC", "BDC", "ABD", "ACD", "BAD", "BCD", "ABC", "ADC"]),
])
def test_printed_angles_survive_ocr(filename, angles):
    pytest.importorskip("tesserocr")
    text, error = ocr.recognize((SCANS / filename).read_bytes(), timeout=20)
    assert error is None
    assert text.count("∠") == len(angles)
    if "BAC" in angles:
        assert "тетраэдре ABCD" in text and "ребер AB и CD" in text
    if "ADB" in angles:
        assert "P и Q" in text and "A, P, Q, D" in text
    for name in angles:
        assert "∠" + name in text


def test_printed_point_z_is_not_an_angle_or_a_number():
    pytest.importorskip("tesserocr")
    text, error = ocr.recognize((SCANS / "357d8d955e0b6a54decf2c50.png").read_bytes(), timeout=20)
    assert error is None
    assert "OX || AN и OY || CN." in text and "XBY" in text
    assert "точке Z." in text and "OZ" in text
    assert "∠" not in text


def test_angle_shape_preserves_a_real_z_and_digit():
    from PIL import Image

    # Bounding boxes in the original PNG for ∠BQH, point Z and task number 2.
    with Image.open(SCANS / "221c3359292d1c03366f04cb.png") as scan:
        image = scan.convert("RGB")
        assert ocr._angle_shape(image, (22, 93, 40, 114))
        assert not ocr._angle_shape(image, (-1, 0, 40, 114))
        assert not ocr._angle_shape(image, None)
    with Image.open(SCANS / "357d8d955e0b6a54decf2c50.png") as scan:
        image = scan.convert("RGB")
        assert not ocr._angle_shape(image, (106, 166, 125, 187))
        assert not ocr._angle_shape(image, (22, 22, 35, 42))


def _words(text):
    return [(word, (i, 1, i + 1, 2), 90) for i, word in enumerate(text.split())]


def test_z_requires_segment_context_and_english_evidence():
    for text in ("В точке 2. Найдите площадь.", "Точка 2 и прямая ABC."):
        words = _words(text)
        assert ocr._confirmed_points(text, words, _words(text.replace("2", "Z"))) == text
    text = "В точке 2. Найдите длину OZ."
    words = _words(text)
    assert ocr._confirmed_points(text, words, words) == text
    assert ocr._confirmed_points(text, words, _words(text.replace("2", "Z"))) == text.replace("2", "Z")


def test_two_weaker_q_readings_need_independent_boxes_and_matching_context():
    text = "Пусть P u © — середины. Точки A, P, ©, D лежат на окружности."
    words = _words(text)
    first, second = [(w.replace("©", "Q"), box, 67) for w, box, _ in words if "©" in w]
    assert ocr._confirmed_points(text, words, [first, first]) == text
    assert ocr._confirmed_points(text, words, [first, ("Q", second[1], 70)]) == text
    assert ocr._confirmed_points(text, words, [first, second]) == text.replace("©", "Q")
    assert ocr._point_labels("Пусть P u Q — середины.") == "Пусть P и Q — середины."
    assert ocr._point_labels("Отрезок AB u функция u.") == "Отрезок AB u функция u."


def test_subscript_one_requires_a_lowered_glyph_with_a_stem_and_base():
    from PIL import Image

    with Image.open(SCANS / "3c457ecdc10c65469856b5ac.png") as scan:
        image = scan.convert("RGB")
        # In B₁, Tesseract reads the subscript and punctuation as two commas.
        letter = (22, 94, 42, 115)
        assert ocr._index_one_shape(image, letter, (44, 106, 51, 119))
        assert not ocr._index_one_shape(image, letter, (57, 112, 60, 121))
        assert not ocr._index_one_shape(image, (22, 106, 42, 119), (44, 106, 51, 119))
        assert not ocr._index_one_shape(image, letter, (95, 106, 102, 119))


def test_printed_subscripts_preserve_list_punctuation():
    pytest.importorskip("tesserocr")
    text, error = ocr.recognize((SCANS / "3c457ecdc10c65469856b5ac.png").read_bytes(), timeout=20)
    assert error is None
    assert "A₁, B₁, C₁, D₁ соответственно" in " ".join(text.split())
    assert "AA₁ = CC₁, BB₁ = DD₁." in text
    assert "A₁OB₁ и C₁OD₁" in text and "четырехугольника ABCD" in text
    assert "P и Q" in text


def test_extra_reading_does_not_run_on_large_or_unmarked_input():
    from types import SimpleNamespace

    large = SimpleNamespace(width=2000, height=1600)
    small = SimpleNamespace(width=800, height=600)
    assert not ocr._symbol_corrections(None, large, "ZABC = ZCBD.")
    assert not ocr._symbol_corrections(None, small, "AB, CD и Z. Угол A равен 30°.")
    assert not ocr._symbol_corrections(None, small, "1. Отмечены точки Ay, C,, D.")


def test_parallel_segments_need_two_confirmations_without_a_named_m():
    source = "В точке N. OX || АМ и OY || СМ."
    alternate = _words("В точке N. OX || AN и OY || CN.")
    assert ocr._confirmed_points(source, _words(source), alternate).endswith("AN и OY || CN.")
    for suffix in (" Точка M.", " Точка М."):
        text = source + suffix
        assert ocr._confirmed_points(text, _words(text), alternate) == text
    assert ocr._confirmed_points(source, _words(source), alternate[:-1]) == source


def test_tetrahedron_requires_matching_ink_and_references():
    from PIL import Image
    image = Image.new("RGB", (200, 30), "white")
    text = "В тетраэдре АВС выполнены равенства ZBAD = ZACD."
    original = _words(text)
    box = (10, 0, 100, 25)
    original[2] = ("АВС", box, 80)
    second = [("ABC'D", box, 80)]
    assert ocr._tetrahedron_label(text, original, second, image) is None
    assert ocr._tetrahedron_label(text, original, [("ABCE", box, 95)], image) is None


@pytest.mark.parametrize("filename,required", [
    ("3418800db3bf78460b9ab361.png", ("тетраэдре ABCD", "∠BCD", "ребер AB и CD")),
    ("357d8d955e0b6a54decf2c50.png", ("OX || AN и OY || CN.", "XBY", "точке Z.")),
    ("3c457ecdc10c65469856b5ac.png", ("четырехугольника ABCD", "P и Q", "отрезков AC и BD",
                                     "A₁, B₁, C₁, D₁", "BB₁ = DD₁.", "C₁OD₁")),
])
def test_rotated_jpeg_geometry_labels(filename, required):
    """Simulate camera orientation and compression using only public catalog scans."""
    from io import BytesIO

    pytest.importorskip("tesserocr")
    from PIL import Image

    encoded = BytesIO()
    with Image.open(SCANS / filename) as scan:
        exif = Image.Exif()
        exif[274] = 6
        rotated = scan.convert("RGB").transpose(Image.Transpose.ROTATE_90)
        rotated.save(encoded, format="JPEG", quality=88, exif=exif)
    text, error = ocr.recognize(encoded.getvalue(), timeout=30)
    assert error is None
    actual = " ".join(text.split())
    for label in required:
        assert label in actual


def test_parallel_segments_still_need_two_distinct_boxes_and_no_m():
    source = "В точке N. OX || AN и OY || СМ."
    second = _words(source.replace("СМ", "CN"))
    assert ocr._confirmed_points(source, _words(source), second).endswith("OY || CN.")
    for extra in (" Точка M.", " Точка М."):
        text = source + extra
        assert ocr._confirmed_points(text, _words(text), second) == text
    assert ocr._confirmed_points(source, _words(source), second[:-1]) == source
    repeated = source.replace("AN", "CN")
    second = _words(repeated.replace("СМ", "CN"))
    assert ocr._confirmed_points(repeated, _words(repeated), second) == repeated


@pytest.mark.parametrize("context", [
    "На отрезке CM взята точка B.", "Дан отрезок СМ.", "Дан угол ∠AMB.",
    "Отрезок МВ равен 2.", "Дана точка M₁.", "Дан треугольник МВС.",
])
def test_parallel_segments_keep_m_when_used_in_another_label(context):
    # The English pass disagrees only about the final segment.
    source = f"В точке N. {context} OX || AN и OY || СМ."
    alternate = source[:-3] + "CN."
    assert ocr._confirmed_points(source, _words(source), _words(alternate)) == source


def test_repeated_parallel_label_is_ambiguous():
    source = "В точке N. OX || AN и OY || СМ. Также OZ || СМ."
    alternate = source.replace("СМ", "CN")
    assert ocr._confirmed_points(source, _words(source), _words(alternate)) == source


def test_blank_gap_keeps_real_prime_and_rejects_out_of_scan_boxes():
    from PIL import Image

    im = Image.new("RGB", (22, 24), "white")
    im.putpixel((8, 11), (155, 155, 155))
    assert ocr._clear_gap(im, 8, 12, 1, 21)
    assert not ocr._clear_gap(im, -1, 5, 1, 21)
    for y in range(2, 6):
        im.putpixel((10, y), (0, 0, 0))
    assert not ocr._clear_gap(im, 8, 12, 1, 21)


def test_tetrahedron_extra_letter_must_have_separate_ink_before_next_word():
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (140, 30), "white")
    text = "В тетраэдре АВС выполнены равенства ZBAD = ZACD."
    original = _words(text)
    original[2] = ("АВС", (10, 0, 69, 25), 90)
    original[3] = ("выполнены", (82, 5, 130, 25), 90)
    second = [("ABCD", (10, 0, 89, 25), 80)]
    draw = ImageDraw.Draw(image)
    for left in (10, 30, 50, 70):
        draw.rectangle((left, 2, left + 18, 24), fill="black")
    assert ocr._tetrahedron_label(text, original, second, image) is None
    original[3] = ("выполнены", (98, 5, 130, 25), 90)
    assert ocr._tetrahedron_label(text, original, second, image) == (text.index("АВС"), "ABCD")
    draw.rectangle((70, 0, 88, 25), fill="white")
    assert ocr._tetrahedron_label(text, original, second, image) is None
