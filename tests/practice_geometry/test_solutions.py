"""Pin every reviewed statement to its independent mathematical check."""
import hashlib
import json
from pathlib import Path

import pytest

from services.theme_registry import theme_title

from . import (
    constructed_nine,
    areas_ten,
    solids_eleven,
    grids,
    constructed_nine_lower,
    constructed_ten,
    constructed_eleven,
)


ROOT = Path(__file__).resolve().parents[2]

# Statement digests keep the check matched when rows move. Calculations use
# the published hypotheses, never the number in the answer or worked proof.
GROUPS = [
    (constructed_nine, "G9_T18", 4, (
        "c453bf1d70300db9cb4e913f27af0c9f19ac615e48394428fe1c88b949aeaaec",
        "fe33a148cd7807fd6b17e441569fa48d5e819590d0fc861fcd7adb4d919642f4",
        "e0bd723b0df62aeabdc056a00f592cf71ca617a5b2c94b0435107a01e3277e30",
        "a04c4421ae816a2b2582a0b55e7382dc8f7ab6fc1039313eeeed3192eb56db0b",
        "1b318d04bcc5e9b3c50ae8f9806ae0edc1a7c904d89777f44ec8c7d8d4fba635",
        "dbe37113c69c0e0c1eaba418a9919f0b290d1b77af17431a403bb88a86498089",
        "fd22c8881683970df9b72fa562c48caac38d064a4a9e776af0e51d4d36f81368",
        "1e5a8d6c80a931544f72ef1f046f2644cb8be4db572d51071fe3a5aa9d70c8db",
        "13cfb1d89a4bca1c0baa09af9c6db1ee4cce6d2a1c93017248d65571802500bf",
        "b6b2d673b6cdd4d7008f2cae4876607b473b6c4b39fad8cdb6cd278b1fcfa517",
        "e67e683caaf6d55a0e9668fb2751c74a7822db3a34622e07bd94165f4f51bfc2",
        "4f41435ea1f4bf2ddd17f891cd8c91e35f084791ebc0781ab573f80a73716fca",
        "f0cafc599583efff36c00af4d002d153c66a2999a5efca87f32c6a5b72e950ec",
        "4f2e0ea8c18ccc92efaf79da9bbfb97bda84325a2ae69071fd33a57d6e701327",
    )),
    (areas_ten, "G10_T17", 3, (
        "7a70a0ecb1587602b436078ac1bc6907d74c83d2c8fefde37df25109a16a64ca",
        "65695be2cedb23b1b1c6789d0c7c448abb1fa0c3be7658c9317857bdb311ab8e",
        "adb826662ba8fbc8aef77e58bd8344fd53ce50f50e83199c74c21336c816e2f6",
        "2fb131132497e69cc4a7c64298554fb5696bd35cbbf527b044d37a24c0280d5b",
        "b6f7a56c6717982af9de184bac4c4e28fe60b3e18d16ad160760a839334c0006",
        "692f356c3738c02d82d5319383d53cb89f24d0d3dc2da8bb9a647876869516d0",
        "d65bad17e053a253cec3820af59697696f15c579f42e9041ed0c4b59896b00a3",
        "0616f4dfbb832a8e719910ebb9a59fe5ee848c3d2a78355c6b4fea9a63a1c717",
        "6f2a750d58607b60009f29717523788e719ee05cd8329482de1acf2357130421",
        "553b29a1c36fc73a6b17bd686f9059a2c8f4f1197c2c67044b4e5ba1bcd318b8",
    )),
    (solids_eleven, "G11_T20", 3, (
        "6f3a849b8fda2f0e2f0716aa8c981df7bd8c1fd974bf3dbaf1f1f6e94b26d265",
        "227926210990165d7220c872f2faa9d4e6459f531122fd527ce981a4f80d616c",
        "6540b69c88cca2b6fa23af37f381a4a285e5a8954ea9574563f933ecba9d4c89",
        "e8935a96be3ded2e1f2741b57281bb3505181132911dd2fe29e787b4efac14a1",
        "37bd90f55c996c6f57f4a1a4e1b55c045e6e41a9edf588f29939b349a25d093a",
        "23bf5a6bbc67ad7da31115db611dc33ee1a7ee32ac7337d4c43885062f671224",
        "aa02a830405f18ed6a52388aa114d9cc367ac85e9510b1c9064a3acbc004bfde",
        "8a04dbba98d9c98973fada87cbf43f5ba3e6d3ac18d8f2c869dd82e9afe7f0bc",
        "5341cd3c561b59d4ec3f78b9cac6c9448d76a50e70cab9700ed30f4b6f032e7a",
        "3593aa8cc4f7cd57f990aa64d548d0373d038bab7619401a3aeb8da40a53a345",
    )),
    (grids, "G10_T14", None, (
        "3d0552cead84aafd076d4c3d43f44a6130274f991fbd74801bfac2d110e53270",
        "a98fad242ee636df1e281a5ef8236a72b50045bd01cfbcc72d4d7e7084b55724",
        "4605a449c813a1e8ad1fc86c7fe2a1d4d082c05b9f49cc9b775da3bbb0462c12",
    )),
    (constructed_nine_lower, "G9_T18", 3, (
        "3e5cdfaeb95e0d33c17149c4081aaa0f7ad8dc9630a70aa121ca211b105fe3eb",
        "80c99e153ad0925a9944edfdb6fc1d8981e3fd2390ae6712011a4365f2db2039",
        "072d6dde7fa17a9e86c5899cfe2c6a6af4548a8f9ed4a312be532db79b6526b8",
        "95d611c7348f2fa58867db35560fa8b82e30cbf417503d8e58d3e600f17261fa",
        "8e924305e52842053e09fb78638879f8330f7b1a2329c53cbc4492e0d9e2fcb5",
        "48d7d4ed1f11404a59e2788e1ba41d7af043a4eaa46ac974ec6581625aeaedee",
    )),
    (constructed_ten, "G10_T18", 4, (
        "c062c8ae3b4aea076a9f41d9cc7ab0f0f65770056d585aeb5076407b5707b1db",
        "2c0b51c7703dc58459f213453d4856cabf9063e2991b6a39c62cc38995902706",
        "a8eab8490110858723e4b967b3efd26e01fa791de29d5a32aca5aabd91b3e436",
        "99975a42315df304d29d3e2ed53b64df2a81e93b4806decabc0aa2a6885e75a3",
        "13f3d778f77493a8ef00fc9e59eef0a6337ab3b9c8198b8a9b250532c977b39a",
        "ea28bc6e94b371b5ddbba90bd04fa2f784172682a49e420645a8b3d2e5c2fec0",
        "3cbb400529f1a461d5ecee6fa938c0c80fec017d90443ed3f2f4fc26a6dafca6",
        "9f69dc2a66190f63a2ada1048a68d0907d1d5b4d5a36716df163406bb1783c56",
        "60195457330abdaef1e36f112962197b535378416a86e6c3dc9d42279ea7ccb1",
        "8b39934efc4c77cee63ecf9a3f8e7e43db21d776e73b1c3fd1684cf0a7d98411",
        "efef2d0c3f24efae83b9dbe71a2d067d7ed0741844006b78ae5caf9e49fda112",
        "455492e243deffbf09b6e0b22e7a0eb1c7227b035bc697e6ce6b1da8a42aa31b",
    )),
    (constructed_eleven, "G11_T19", 4, (
        "0198a438fc1a225230612c97b9a648c27d84d06ca3114f0eea417a8baed96c6b",
        "9415ca7b8f03dc7a72f0794c4e03a98a4db7869d59c2e62d2da95fcd96272bd3",
        "f809ddcb3a26d60ace22d05eb6d2882ec8e0b877446179c048b85d333b87768a",
        "9caaa66923baf89aa33656c67172fe8dc159575380f67aa5a81ec474ae6071ae",
        "1133a55eb7e2872672e6c51d11961b53c6553e69fc6525943948ee4193f0686f",
        "1c482ce9d13de74d71604695bcdc30e3000278d754de8174886e7b3ebac0bde5",
        "fe97b487dd20857bf7987bbf045e8c53f19cadf37a8fd1e550c9e0b5861519ea",
        "e3d84bc3b3c7d2c3082ca7c3faff889ae24b98f4745fce87c1c86ae05fe19887",
        "2900d043a8f2e42a15c7a816075c2ca4ea377f8ff26c241a83d4f101d7f231d1",
        "4e77643d94af28287dd74769c4a542f2c53057e46fd735a5177ba8cc06762937",
        "ebf03b74c72877066d9fc4c001de5bc86d8252115a4d0143d677e703484dc9bc",
        "221463d6a300bc50e81eef3e03d2c9fabb05a801251c77caa735bf3bbb1a2f12",
        "e00acd5e8bea1206ddd243dd59f865a43fd33e2bcfe95c037526bfa6f6401187",
        "49a0f22550538ced39894a618d54264d2a837b4420937ee5a11bf5fd577b3695",
    )),
]


@pytest.fixture(scope="module")
def bank():
    expected = {key for _, _, _, keys in GROUPS for key in keys}
    found = {}
    for line in (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines():
        task = json.loads(line)
        key = hashlib.sha256(task["task_text"].encode()).hexdigest()
        if key in expected:
            assert key not in found
            found[key] = task
    assert set(found) == expected
    return found


@pytest.mark.parametrize("checker,theme,level,keys", GROUPS,
                         ids=[m.__name__.split(".")[-1] for m, *_ in GROUPS])
def test_new_answers_and_statements(bank, checker, theme, level, keys):
    rows = [bank[key] for key in keys]
    for row in rows:
        assert row["grade"] == int(theme.split("_")[0][1:])
        assert row["topic"] == theme_title(theme)
        if level is not None:
            assert row["level"] == level
        assert row["verified"] and not row["failed"]
        assert row["correct_answer"].isdigit() and int(row["correct_answer"]) > 0
        assert len(row["solution"]) >= 200
        for text in (row["task_text"], row["solution"]):
            assert "$" not in text and "\ufffd" not in text
            for left, right in ((r"\(", r"\)"), (r"\[", r"\]"), ("{", "}")):
                assert text.count(left) == text.count(right)
    checker.verify(rows)
