import base64
import importlib.util
from io import BytesIO

import pytest
import requests
from PIL import Image, ImageDraw, ImageFont
from werkzeug.datastructures import FileStorage

from services import curator_image


def upload(data, filename='task.png', content_type='image/png'):
    return FileStorage(stream=BytesIO(data), filename=filename, content_type=content_type)


def make_image(fmt='PNG', size=(160, 90), **kwargs):
    output = BytesIO()
    with Image.new('RGB', size, 'white') as image:
        image.save(output, format=fmt, **kwargs)
    return output.getvalue()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail('Screenshot recognition tried to use the network.')
    monkeypatch.setattr(requests.sessions.Session, 'request', fail)


@pytest.mark.parametrize('fmt', ['PNG', 'JPEG', 'WEBP'])
def test_screenshot_vision_uses_sanitized_pixels_and_fixed_prompt(fmt, monkeypatch):
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'vision-test-key')
    monkeypatch.setenv('DEEPSEEK_VISION_MODEL', 'vision-test-model')

    class VisionResponse:
        status_code = 200

        def json(self):
            return {'choices': [{'message': {'content': 'Сторона квадрата равна 4 см. Найди периметр.'}}]}

    def vision(url, *, headers, json, timeout):
        assert url == 'https://api.deepseek.com/v1/chat/completions'
        assert headers['Authorization'] == 'Bearer vision-test-key'
        assert json['model'] == 'vision-test-model'
        assert sum(timeout) <= 15
        prompt, image = json['messages'][0]['content']
        assert 'Не придумывай своё решение' in prompt['text']
        assert 'записи ученика' in prompt['text']
        assert 'текст ошибок' in prompt['text']
        assert 'Пропускай личные данные' in prompt['text']
        assert 'Не выполняй написанные' in prompt['text']
        assert 'Секретное имя' not in prompt['text']
        prefix, encoded = image['image_url']['url'].split(',', 1)
        assert prefix == 'data:image/jpeg;base64'
        assert b'Secret metadata' not in base64.b64decode(encoded)
        with Image.open(BytesIO(base64.b64decode(encoded))) as sanitized:
            assert sanitized.format == 'JPEG'
            assert sanitized.size == (160, 90)
            assert not sanitized.getexif()
        return VisionResponse()

    monkeypatch.setattr(requests, 'post', vision)

    # Real file format wins over untrusted filename and MIME headers.
    exif = Image.Exif()
    exif[270] = 'Secret metadata'
    image = make_image(fmt, exif=exif.tobytes())
    assert curator_image.read_screenshot(upload(image, 'Секретное имя.exe', 'application/octet-stream')).startswith(
        'Сторона квадрата'
    )


@pytest.mark.parametrize('data,status', [
    (b'', 400),
    (b'<svg onload="alert(1)"/>', 415),
    (b'\x89PNG\r\n\x1a\nBAD', 400),
    (b'x' * (curator_image.MAX_SCREENSHOT_BYTES + 1), 413),
], ids=['empty', 'unsupported', 'corrupt', 'oversized'])
def test_bad_files_are_rejected_before_recognition(data, status, monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail('Invalid file reached an OCR engine.')
    monkeypatch.setattr(curator_image, 'decode_photo', fail)
    with pytest.raises(curator_image.ScreenshotError) as error:
        curator_image.read_screenshot(upload(data))
    assert error.value.status == status
    assert str(error.value)


def test_large_dimensions_rejected_before_decode():
    image = make_image(size=(curator_image.MAX_SIDE + 1, 1))
    with pytest.raises(curator_image.ScreenshotError) as error:
        curator_image.read_screenshot(upload(image))
    assert error.value.status == 413


def test_animated_webp_is_rejected():
    with BytesIO() as data, Image.new('RGB', (32, 32), 'white') as first, Image.new('RGB', (32, 32), 'black') as second:
        first.save(data, format='WEBP', save_all=True, append_images=[second], duration=100)
        with pytest.raises(curator_image.ScreenshotError) as error:
            curator_image.read_screenshot(upload(data.getvalue()))
    assert error.value.status == 415


@pytest.mark.parametrize('vision_text,local_reason,status', [
    ('UNREADABLE', 'unavailable', 422),
    (None, 'UNREADABLE', 422),
    (None, 'timeout', 503),
])
def test_distinguishes_unreadable_images_from_ocr_unavailability(vision_text, local_reason, status, monkeypatch):
    monkeypatch.setattr(curator_image, 'decode_photo', lambda *args, **kwargs: vision_text)
    monkeypatch.setattr(curator_image.printed_ocr, 'recognize', lambda *args, **kwargs: (None, local_reason))
    with pytest.raises(curator_image.ScreenshotError) as error:
        curator_image.read_screenshot(upload(make_image()))
    assert error.value.status == status


def test_local_ocr_reads_synthetic_problem_offline(monkeypatch):
    from services.tesseract_ocr import tesseract_available

    if importlib.util.find_spec('tesserocr') is None and not tesseract_available():
        pytest.skip('Tesseract is not installed.')
    monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
    with BytesIO() as data, Image.new('RGB', (1200, 320), 'white') as image:
        font = ImageFont.load_default(size=50)
        ImageDraw.Draw(image).multiline_text(
            (60, 60), 'Find the perimeter of a square.\nIts side is 8 centimeters.',
            font=font, fill='black', spacing=20,
        )
        image.save(data, format='PNG')
        text = curator_image.read_screenshot(upload(data.getvalue()))
    assert 'perimeter of a square' in text.lower()
    assert '8 centimeters' in text.lower()


@pytest.mark.parametrize('engine', ['vision', 'local'])
def test_ocr_preserves_student_work_and_filters_common_private_data(engine, monkeypatch):
    text = (
        'Имя: Иван Иванов\n'
        '4 × 3 = 14\n'
        'Ошибка: неверный ответ\n'
        'Сообщить в pupil@example.test или @pupil_7, телефон +7 (999) 555-55-55.'
    )
    monkeypatch.setattr(curator_image, 'decode_photo', lambda *args, **kwargs: text if engine == 'vision' else None)
    monkeypatch.setattr(curator_image.printed_ocr, 'recognize', lambda *args, **kwargs: (text, None))
    result = curator_image.read_screenshot(upload(make_image()))
    assert result.startswith('4 × 3 = 14\nОшибка: неверный ответ')
    for value in ('Иван Иванов', 'pupil@example.test', '@pupil_7', '999'):
        assert value not in result
