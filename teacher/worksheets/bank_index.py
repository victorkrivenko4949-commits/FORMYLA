# -*- coding: utf-8 -*-
"""Read-only индекс FORMYLA_BANK.jsonl для конструктора листка.

Читает тот же файл, что и daily_tasks/formyla_bank.py (``_BANK_PATH``), ничего
не пишет. Словари: by_id, by_grade_level[(grade, level)], by_topic[topic],
by_grade_topic_level[(grade, topic, level)]. Загружается один раз (lazy),
сброс — reset() (для тестов).
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
from typing import Any, Dict, List, Optional, Tuple

from daily_tasks.formyla_bank import _BANK_PATH as BANK_PATH

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_loaded = False
by_id: Dict[int, Dict[str, Any]] = {}
by_grade_level: Dict[Tuple[int, int], List[Dict[str, Any]]] = {}
by_topic: Dict[str, List[Dict[str, Any]]] = {}
by_grade_topic_level: Dict[Tuple[int, str, int], List[Dict[str, Any]]] = {}

ID_FIELD = "position"

# Старый индекс сохранял первую запись для каждого position. Из исходных
# 18 724 строк он открывал 15. Закрепляем именно эти условия, чтобы новый
# порядок строк не подменил задачу в уже выданном листке или ведомости.
# Ключ SHA-256 формируется в _fingerprint. При правке условия, класса или
# темы закрепите новый ключ за прежним ID до публикации изменений.
_PINNED_IDS = {
    "08c00a19f96613bf2dcd94be1a6a9545380776a6cc7cb6a3ccf030572cb15f0c": 1,
    "e844a191255c6211a1f5c3c4f391e20dba955ef50fcf5f3b41a09e6cb269bb9e": 2,
    "902404d5c1a82934d369302ae3f134594642ea658e8ac67dfdc3dd878a7f991e": 3,
    "6e7d1071da737769314a7bfb67161c5daef36bfb3130917c2941a0e61a589360": 4,
    "da324ec4dc12a665496ac8b494db93a88f2733a1209be95809182106e448993c": 5,
    "cbab1edc9c469cce5db96d92e90a788b48fd8a8de8141a085bb1d71e371e9a30": 6,
    "c56fc29ec7dc6da3956e59daa233803ecb626b8529b3dfa2691fadcec9edbd08": 7,
    "2fe7d3dc3e57e58c72dd1dfeb4411cb259ef3ea2a0a87c1c016576ce915c40f8": 8,
    "105de5fb347e7e2eabf22953a7b1c178726b707ab6c0b1285aa731d8b7cca548": 9,
    "5503e4613ee0b4ef9d796b9b062ca83dc0e4131cae200f02c68c94140201b245": 10,
    "623a2adbebc2549efab57638c5f0f3cb342c536f258ca6fcf623f883cfc0463e": 11,
    "4173395305f9a13aa4d4d4a3526b0e515d2154559b86c71610d576a0f29feddc": 12,
    "c75ce1a284969358b1e1ddbb5464bbcd7e3ba67b51b11ba42dc1182555d16f02": 13,
    "ba3666e6ee1407a53182285478b6caaa13aae9a08bb88662bfed9d0fe121b0c5": 14,
    "84ad9914268d315d993a89a30499417fbc648ecc02eb508f21f054698a87041d": 15,
    # Уточнение про первые девять чисел в задаче о среднем.
    "6effd42306fbbe00356ba45e51ea18ff6737c32b0a8eab4213e51050901f03d6": 782718577,
    # Проверка задач о гарантиях и арифметики. См. docs/BANK_CORRECTIONS_KEYS.tsv
    "01ced86c2c45df0613eb767507e2d4f5ca227e6dd326e4c92424d276566ead43": 1825110638,
    "02fd7794db1155cef3e151919df39fce06aad1d9646801eb1255c9e30068dc54": 1845022841,
    "087a1b6fa2b789a554b5ba7bfae59d4b0c4fdea82a0e1841cea00c1981546ab6": 464131434,
    "0f07535f09a6c4c10f512adc5e95e6ec2c9c13f6050678b83e61c7b737e0af6f": 1803549360,
    "101ee2528a0d5fcbf079dab2fe0e3b075828cbfa84a2084e04f898dbb86508ba": 815012405,
    "12137995b93ef596614ea2b99f5f049c31e05cb4a995e8a0f350e97c54e412c5": 494275711,
    "16400ea6b09656d0c903175c403543047f42593f509929f0f70153c196c7ef02": 1581371261,
    "171db6f670f301b5aaf6d69df06f30ed5019f33b88529eb5e70498e44de65732": 1909695729,
    "18dbf8e56f1b585b23f716f93a86aa21dd3023d98a43de668b67a70f9a4e51be": 1205064038,
    "2063f0ee7d9c74c8c9f38ad37210648b99b22c1142e9517976e291fd27e50651": 1727600857,
    "2984d65bcb80615f1463cdef9db9d7bfe4b3e82f8a062603d21e0f1ec10381db": 345743381,
    "2abbc331b01db29405448d4e32bce03469192956a0cb779d7327deb51fe5c833": 261402507,
    "2cabd214e39390754736a56f4427ed4a5b496f8b00c6b81af38e6110e4d2d654": 135706809,
    "2da065cefa2298d8cb5a42b2b5d001316e5ec3684b35051e6e9b0cdf998b2ceb": 52538444,
    "2deba4df3c416f37513cab48c33323d99303a3380109635163fa3f3d7e98a95f": 292926173,
    "2e4cbb81060ef5ad1041e216bc796226129ddd79e7c749fae7ab6ce8db406cb9": 175215245,
    "2fcaeaf6c91f52d504ba96489baa408d4f2ce41413e1567525cfa875053b1d85": 1122660369,
    "300021d35a4dabbc69f8581fea3371b8fe899e8ba40b3f21422a73f0e26aeadc": 1304391189,
    "31f9f810f46ee00dcd666f9ccc6fb53d950d2ec8f440f29b7ff0547c95d483f0": 1039208015,
    "3328afa133fc69a7c97885b0b97380250f591ca709857610f434ca0e3ff44eed": 1080001556,
    "3718521ab1492ff87504a02bb891664779aa7f17adc87281f2b03990e1e1965f": 175133632,
    "38681fadac199ab5b9f90718d56cd1512941e146cc723dbdd8589c30af5727b0": 622774972,
    "3932ca8d07f8dbd49b25f5deab31e5327ae5d0a6af417c1b6a10e53bc62469c6": 447102853,
    "3d8333b06eead58656461cc23ec3adf72c8a15388a6e9491ea082df7a02922e4": 319616774,
    "3ec1e7a0ba5fa315ef4b75e4051b78c9ee2c372d10bb970e1a5d59055b2240d5": 635336577,
    "40c1ce61b505138d79c30dfc9204319c08ab68057a867e52ed47a75cec2832ed": 655106972,
    "445b63354a048905a886700cb0ffd77491b7ec54b315bee7daefc1d7936cc2a5": 1236065889,
    "4b2163c8e298217e2b2424d29eecaee6862f07b84d001683544163325577bbe6": 1499991276,
    "562db6f5d98daef1c140c0605af3712fb1c4c14803cb8f0aab68f6978850b4a9": 763367285,
    "569b965c02930b830dec10f2e3cc76999e0f7cf98c1a74c998754cd80a50866f": 1175858118,
    "5add3ad9e582a3052fe1ac6e5ad57881795d1684e9668bbc0bf7a992c5e5097f": 1753912692,
    "5f23c045c8dbf703fe234e93f2a67b8b64a7e9e2b35f7c966602a17eade11750": 1451685029,
    "646084439c388eafbac4c5a535729dffefb45b600168584cb6afbb827a5fe2e2": 1381958251,
    "64c53d444f7af7a554766f41cb93c6ccd74404d1209b5b68cea7299961486cb1": 1857648646,
    "68ee4e8c4220d069b86e2ebe4f97964d503bb8056d62db04c76e554236eeee40": 1243995832,
    "6aa47e71cee0c28733385d35b07fccb60880f43b920e1d79bbb4538c90bb89ae": 772816740,
    "6ab71d3b3767aa85e58627435de1d6e88d3d94cd6d135f6bf46aea5fa2e2d344": 514338122,
    "6b098ba1a9660009e7d6c0f3629ab6a249e485a0e6b8dda3b6bede12087baa6b": 1354881594,
    "70fa93c343d26b78b00592dfc30ac0eb7c84ffd16619bb38ebdc312f4011f683": 1602192522,
    "75f95997f039b91708304c855b330d57b38b4d814f85da2ddc84367ef35c1c06": 1054117304,
    "7847a7bef2c55a32a1d67681d59daf83569ca71dae07c92c5456ec0d0858bd2b": 1138260025,
    "7a1a10e996297d6174e89ce27e38843fdd4b040104c953bcc159e0b49a04f036": 287680110,
    "7e9dd181d9543984ae2cd4c51cdff07f13dc9697da5aa454f4b5667866530e35": 1571175631,
    "8010a41d869a88d34929753c39ad348b070af4d42f59b0807056846e6dcc3421": 2036327831,
    "84be086b36bcc990de99e74ca21a058e6b8f657332627711f7a765a95007d034": 1744637246,
    "92c5805f6ed9f9a2362bb0ecf9dc8c095065cc2b0b34bcf9f2b2378d81fc1bae": 115237583,
    "97dfac13e20ca070fbd4fa6396788b69ea921be8f422483ba254ddbcb1797fd0": 314550588,
    "99653bba0d9b460c0733e8b418729b8ac3b259a4fda0f01e234fe69b4df12379": 1762320588,
    "9f884d9509cf194aad70cc52363cbab63a6df3cfbb4c014334334865f9fe507c": 492250656,
    "9fdbf5c675638624f75ad57c89a9aab27d9b6973cbf488ac78ecae38d541631c": 345402728,
    "a776c40097696b4c4761b9cbd787201fbaf7aff2b6b33de33a335ec7be06fe9a": 1622638455,
    "aa9dad44a58d404f42de9d9314139dedd37d065d254db9be8521a6af3f74a7ac": 1565713504,
    "af6730aa8ea8362866b5b3c4d2b781dc21a7ee944e362cea74714872f079fcbc": 6397418,
    "b90ea33848d8933eb70488c1d3c06e44427ec7c5ef01699da14ffc3195b03d00": 1032713165,
    "b9d87afc5bf1e0c86513e37ff6b50f84e1c831b491531f3ee24e72ca72ec4383": 877225535,
    "c805c0b7e2b93afd9c52d7d844217961f33287b4b3caef38a17849304e67c2a4": 1614564018,
    "c9bbe5e4e2050566cd49e3dbd4e487ee8eda83169a997aa742291b9e3b9d65a4": 1586869291,
    "cc9175588507fbaad3480c30feadf914adce5c74ecc25310956d04c6ad95bfa3": 937579959,
    "d19e26205f2aadf88cba8e8fdedba9599c4aca69195260364c8f49762e4b1dc1": 1000985159,
    "dad6c220272a295b825e883be2df903e668883b87bbe8ae44242062360b7eab6": 623465691,
    "de34b87e7a2001f2cf90285a43f289f8a7d19333b0e040645846e939f3837558": 95532114,
    "de68dcf87c3d51583534caa0b83a54956f85c2e6ea774d7f54d9aab483fef0a0": 1544130684,
    "df7e5abd56fa3d66af209d084630a2338b14935332a240c1b8d95fad05cbbdf2": 1441123295,
    "e04125ed3f87128e811b97599bd7a007738a61af04f75b474536cd7c9c6a079b": 1610501810,
    "e451279071193ef0d4253bd1e324a343b57ba5baa44b192f6c422edd8981b2f4": 717888563,
    "e5b39ecd46fdeb52fa8dfbaeb0dc57d1b798a22d2e657689c1f222e7dd73d5fc": 1996970855,
    "e7b04b0200390b383949bfd05154803197b91826b8bc54d185ae5a072a4ea591": 867390761,
    "f5f2727b3c355c00802b7be0cef8dc322073e68dc80de1145ca07755e1608553": 2030902645,
    "f6d71e520e7ff34b91cdfa250826da330384f23077f163a46202dd7f3a443bd9": 1059294901,
    "fc6ed36e7ba7a3fb95dc04600545982ed0712c1ec0e8fa1cfdaeee8978a5f7e0": 1511170202,
    "fd4e50bdc67b3b276468fe14c4c44e43d15f96499f71f56e540adc971436fed2": 682331547,
    # См. docs/BANK_EDITORIAL79_KEYS.tsv
    "0a73f7aaab01919da76b04fde4765112c8182156bebfe29840ddc09e155969a5": 1682282976,
    "35b7e73f7233143890b503366e36058dbba022822d33ee693259aa45a811feb4": 1685055828,
    "3f0380b84140696afddd4e0ab5f29b30fc1561a2a917bd06bc6b8d2ffc177f2c": 1085858492,
    "47911f47a001d36977d48247a3b9d9d100a4166bcac17d0e5294226528895c8f": 410168220,
    "602f390c8af68f416e633771fc1a06b96e65d294f09c33962eab4d739ff425cb": 1190954193,
    "60bc18f86a50a7d5c668ea1a7e57c23a0472665f4dc32d2d5222d39cbfbe59c8": 79138460,
    "63c26a5bd9d686f878c5332e7b4328341925a431ee9e0fb7c814b59faae45011": 1231005015,
    "65f1a62e22d9c7b45cef980fa6299c6a59ba5f0e300eceba32b245c7643dcdaa": 885321092,
    "746e337ef080b89a6d0781d4bdf631c7bd5c9c6b23104e4297ba2782fee5b40a": 226248644,
    "7974d41183c42f9c0a02cfcdb7c2f3c8fe1d23ce2720cc9b1261bcb5c11992f5": 1984570126,
    "7e584b24c306c884c9e0482ccdf8d128be0b3d0c81f349fcfd0bc3cccd616f38": 1436141215,
    "85f125611ac094c9669e73f83342071228897c4cdd916d4c416a9149cffc684e": 832034123,
    "8eeddf5bf4d5bd570bbffdb64f3146c3cc5e2d283d325c5cd15a59bd073c5f13": 1591405334,
    "c607389bc9e9938d1ad2cdd4ae0cedcf71db8e08f81845cd81cfd769ce85aa08": 1744444890,
    "cf287d705611f4be02e889e0326a49ec2c0ba884315b212cec227599c9ec581f": 1814102280,
    "d51aa2119ce1672b60c10c2776547505773fa2b4b91763ff8161996efea04a90": 946232014,
    "ec441132c7fb7ec56f4ad11d8380c203ba58b10c28837501b355f146ad65f689": 1687313895,
}
_MIN_GENERATED_ID = 1_000_000
_ID_LIMIT = 2 ** 31  # WorksheetTask.task_id и WorksheetMark.task_id — INTEGER.


def _fingerprint(grade, topic, text):
    # Перестановка, правки решения, ответа и уровня не меняют ссылку.
    return hashlib.sha256(f"{grade}\n{topic}\n{text}".encode("utf-8")).hexdigest()


def _worksheet_id(fingerprint):
    if fingerprint in _PINNED_IDS:
        return _PINNED_IDS[fingerprint]
    return _MIN_GENERATED_ID + int(fingerprint[:8], 16) % (_ID_LIMIT - _MIN_GENERATED_ID)


def _read_rows(path):
    # Если доступен msgspec, читаем большой файл за один проход. Стандартный
    # парсер также позволяет пропустить отдельную повреждённую строку.
    try:
        import msgspec
    except ImportError:
        pass
    else:
        decode = getattr(msgspec.json.Decoder(), "decode_lines", None)
        if decode is not None:
            try:
                with open(path, "rb") as source:
                    return decode(source.read())
            except msgspec.DecodeError:
                pass

    rows = []
    with open(path, encoding="utf-8") as source:
        for line in source:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def _to_int(v) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def reset() -> None:
    global _loaded
    with _lock:
        _loaded = False
        by_id.clear(); by_grade_level.clear(); by_topic.clear(); by_grade_topic_level.clear()


def load(path=None) -> None:
    global _loaded
    with _lock:
        if _loaded:
            return
        p = path or BANK_PATH
        if not p.exists():
            logger.warning("worksheets.bank_index: %s not found", p)
            _loaded = True
            return
        rows = _read_rows(p)
        # Отдельный банк со сквозной нумерацией сохраняет собственные
        # номера. В общем JSONL position относится лишь к ячейке.
        numbered = False
        if p != BANK_PATH:
            ids = [_to_int(r.get(ID_FIELD)) for r in rows if isinstance(r, dict)]
            numbered = len(ids) == len(set(ids)) and all(i and 0 < i < _ID_LIMIT for i in ids)

        # При конфликте блокируем только спорный ID. Порядок обхода
        # не должен определять, что увидят в уже выданном листке.
        from services.daily_bank_hold import is_deferred

        indexed = {}
        for d in rows:
            if not isinstance(d, dict):
                continue
            grade = _to_int(d.get("grade"))
            level = _to_int(d.get("level"))
            topic = (d.get("topic") or "").strip()
            text = (d.get("task_text") or "").strip()
            if grade is None or level is None or not topic or not text:
                continue
            tid = int(d[ID_FIELD]) if numbered else _worksheet_id(_fingerprint(grade, topic, text))
            # Локальное представление. Файл банка остаётся неизменным.
            d[ID_FIELD] = tid
            if tid in indexed:
                if indexed[tid] and indexed[tid][-1] == d:
                    continue
                logger.error("worksheets.bank_index: ambiguous task_id=%s", tid)
                indexed[tid] = None
                continue
            indexed[tid] = (grade, level, topic, d)
        for tid, entry in indexed.items():
            if entry is None:
                continue
            grade, level, topic, d = entry
            by_id[tid] = d
            # Уже выданный листок всё ещё открывается по закреплённому номеру.
            if is_deferred(grade, d['task_text']):
                continue
            by_grade_level.setdefault((grade, level), []).append(d)
            by_topic.setdefault(topic, []).append(d)
            by_grade_topic_level.setdefault((grade, topic, level), []).append(d)
        _loaded = True
        logger.info("worksheets.bank_index: %d tasks, %d (grade,level) keys, %d topics",
                    len(by_id), len(by_grade_level), len(by_topic))


def get(task_id: int) -> Optional[Dict[str, Any]]:
    load()
    return by_id.get(int(task_id))


def candidates(grade: int, level: int, topics=None) -> List[Dict[str, Any]]:
    load()
    if not topics:
        return list(by_grade_level.get((grade, level), []))
    out: List[Dict[str, Any]] = []
    for t in topics:
        out.extend(by_grade_topic_level.get((grade, t, level), []))
    return out


def topics_for_grade(grade: int) -> List[str]:
    load()
    return sorted({t for (g, t, _l) in by_grade_topic_level if g == grade})
