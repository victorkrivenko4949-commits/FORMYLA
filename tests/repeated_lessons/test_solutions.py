"""Each verified answer is tied to the exact statement reviewed by its checker."""
import hashlib
import json
from pathlib import Path

import pytest

from . import angles, bounds, grade_eight, grade_eleven, grade_ten

ROOT = Path(__file__).resolve().parents[2]
CHECKS = [
    (bounds.verify, (
        "242cceebbcc93905e3d3eadde36e3cffc1104701028ece2b232875825a3c7551",
        "b21f086fad090de14c25cc1de4bedc9113b9cb532847c874d708dc7d9a16bc20",
        "84b63897a1cb0a21d35607b615f03495972a9e68d806ccde2ad4fe764824378e",
        "4dcbeaecbf885326a33e7d1ce51c33cbe998ba7fbf1b8ac6a1d708d44968a0e5",
        "2a3eb45b573698b54c92b701ce1ab1b4a342ddb5862fc11e040bf2437823b17d",
        "49f034ce33ed80da238d2049d2e09953c9ce3ea672fe3d071dcc47d88d2ded32",
    )),
    (grade_eight.verify, (
        "146030c8ecd20c86202d4c3c4826809b4ca54b16054f1e8a158ddd7fe264b233",
        "fb4b88691d57d065aec04dfc9806fe61d725e5aed7b3a6ecaf3ccaba490bc302",
        "fff621dffd7176b59d902021f5db4fc21cb6ec535a56d7ea66e6b339cba006d4",
        "b13e5b2fd2a010f5c60f7788b696cb99bde0d270962700a9fbd764ce56c20970",
        "b1fb88cd43ccceb272d6e47623f102ee271b45e97ac585ef7e985b22efc43af2",
        "c032f6fca0d0d72fdaa4575dd264cbf97e5e597d08bbf013d8c4754b088af377",
        "d5a1a6d92d0fca07b909e7ab5d89488aadd5115a4ed138149e782c6baf63721f",
    )),
    (grade_ten.verify, (
        "3292ebf5a6b88710734b72cc0ae8eac789e9943fcfd5334af6040e45d00c39db",
        "74f27f1f4cc4140d58826ef03fb220d1d92df0aa02f866fc46f63ba4e737695a",
    )),
    (grade_eleven.verify, (
        "94f6640bd68c19f2d20810f41729115fd723dc8038c67bf0ed1a350edf3b7c70",
        "575175c7cf4a0d57449a39636103cbe1aa3a157fb90968a933a8944052898268",
        "d141146102373acecc695dcbaefa911d8396a54c07a72035e40e9770669c6e1e",
        "5df7d27e98d81a052335fa96d91bc9f39adced2105cde3d0548638bb81c4ef24",
        "a50c29d7e395782db186c6df1d022419fbc637009b08984b2dd04b9bcb389cc4",
        "45946bf7b42a8c0d78bfab80b4d6fd62f51bbf13082feb3ca1634ee541ae3d10",
        "1deb97801e311210c1dab7a35cfd827a06effe6710e64e198f14e52df36d29d4",
        "56725108e3d954b0be7680662d775131a0d8a1c45dfc0531bc62ad403e8767b2",
        "7dd8fabe4fa88b79ecbf52121e54208c9a33f4b261bc787ec48aaf12d532bd61",
    )),
    (angles.verify, (
        "b4455013def8f1a296b01dcfc7f2f0785065cdb57e7e46b0f5244d93d1aa79bb",
        "f140ee60a0137c77222d7a821e67ab797dda25009795f47b6d5033691c7b6aec",
        "fe7f320895c4f105b7fe556aba24e7e0aeb51008e70717fd8c4216e708da7bda",
        "8a8782cbdefc6474323bc32c7b4bddd77b5fc95200e40765b2df478e038aae60",
        "a9e208dc43ea86e852c5e580f3fd5d0c82f9b4e07d470c8f9e0ca6257b070306",
        "01525f4b75a335b9d75880c6dc58922d371974d5756ff5057c1cf248746b99ce",
        "8a78d46323523d19820fd4fa81386b03f468531631f6b8c8459891cdd52356ac",
        "511de5f7b71d168917e938a221cbd2bcd760e3c6240afa69a21fed39b98bc3df",
        "cc8deca5363da001f95815b83372917583d28f68eaa89fb727add75865aa02a0",
        "148ae0bb868e726c68e511a1e4ac475808bc12aea134f8820b96b45c5784db17",
        "244b7988387c5d9df9390ff766d78930bedd87ad28f161f9251b7e26c30a5c5a",
        "fa05873daf243cc2b5ddcbbe8a91ed340920903d18e1b794299f86b7669b98a1",
        "d3ed4beec0e10db9c35c2ac1125e871077f423e18c1fef3d5307ee2033596dcf",
        "279991f822e7be74adf714afeefba5db92a68472d48a4e172ecd47e49c51d395",
    )),
    (bounds.check_returns, (
        "ea72b7b2f8b413f349a63c8076b53f49668ed6264fa5c3ecc570201418e9f1d2",
        "14ae577251edbca9ba0f99f2febbc3b3a5214d2b2419103156721a800867c1ca",
        "28830eaa2dd42695ab21fb26d566d98fbfa64c9b75ad7b6ad915107f947d3039",
        "6e6363ea46894a337e92785ecc35aad8a010e53fbc0a4f92de349ec85be45de8",
    )),
]


@pytest.fixture(scope="module")
def bank():
    expected = {key for _, group in CHECKS for key in group}
    assert len(expected) == 42
    found = {}
    for raw in (ROOT / "FORMYLA_BANK.jsonl").read_bytes().splitlines():
        task = json.loads(raw)
        key = hashlib.sha256(task["task_text"].encode()).hexdigest()
        if key in expected:
            assert key not in found
            found[key] = task
    assert set(found) == expected
    return found


@pytest.mark.parametrize("check,keys", CHECKS, ids=[f.__module__+"."+f.__name__ for f, _ in CHECKS])
def test_reviewed_exercises(bank, check, keys):
    rows = [bank[k] for k in keys]
    for row in rows:
        assert row["verified"] and not row["failed"]
        assert row["correct_answer"].isdigit() and len(row["solution"]) >= 140
        for text in (row["task_text"], row["solution"]):
            assert "\ufffd" not in text
            for left, right in ((r"\(", r"\)"), (r"\[", r"\]"), ("{", "}")):
                assert text.count(left) == text.count(right)
    check(rows)
