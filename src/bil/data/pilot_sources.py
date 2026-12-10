"""Pinned input snapshots for the private NBA possession builds, one season at a time."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import file_digest
from pathlib import Path
from typing import NotRequired, TypedDict, cast
from urllib.request import urlopen

ARCHIVE_REVISION = "46488f0f8e1cab58fc1256511ea808166a443a15"
ARCHIVE_BASE = f"https://raw.githubusercontent.com/shufinskiy/nba_data/{ARCHIVE_REVISION}/datasets"
BOX_BASE = "https://basketball-data.billmill.org/nba/stats"
BENTES_BASE = "https://github.com/ramirobentes/nba_data/releases/download"
RIGHTS_REF = "nba-stats-private-noncommercial-pilot"
ATTRIBUTION = "NBA.com (NBA game statistics)"
NBA_TERMS = "https://www.nba.com/termsofuse"

# Seasons are keyed by starting year, so 2023 means 2023–24. Shufinskiy names files by starting
# year, while Bill Mill and Bentes use the ending year. 2025–26 is the confirmatory holdout
# governed by issue #42. It has no pins here, so it cannot be captured, loaded or built.
HOLDOUT_START_YEAR = 2025
# ADR-0044 (#133): the concluded holdout season may be captured and built only through an
# explicit ``conditional`` opt-in, as separately versioned conditional research on the V3 event
# source. Without the opt-in, every function here refuses it exactly as before.
CONDITIONAL_MARKER = "ADR-0044"
CONDITIONAL_YEARS = (2025,)
# NBA liveData play-by-play, the only archive feed that may be absent for a pinned season.
LIVEDATA = "cdnnba"
# data.nba.com archives exist from 2016–17, and the first two lack the ``ord`` event-order field.
DATANBA = "datanba"
FIRST_DATANBA_ORDER_YEAR = 2017


@dataclass(frozen=True)
class Source:
    name: str
    uri: str
    sha256: str
    size_bytes: int
    publisher: str
    revision: str | None = None
    # Basename in a local audit capture, when it differs from the snapshot name.
    local_name: str | None = None


# Shufinskiy archive digests and sizes, as recorded in the issue #51 coverage register.
_ARCHIVE_PINS: dict[int, dict[str, tuple[str, int]]] = {
    # 1996-2000 (#491): same pinned Shufinskiy revision; sizes cross-checked against the
    # GitHub tree listing at that revision, SHA-256 computed from the captured bytes.
    # pbpstats evidence archives exist at this revision only from 2000 (start year).
    1996: {
        "nbastats": ("07ada7d7035c4e7e52aa2d597b0f899689d5c17f28e32b8e3145689f7321b8aa", 7_084_828),
        "nbastats_po": (
            "eb66490e104a9a146afbd6dbeea8b620fa1a02b278b4e6792dd1ee3480230ea3",
            423_076,
        ),
        "nbastatsv3": (
            "393f4c34fab62fd20f5550301ddbdca2ff041fa1c11bc2a7e2a734af7537dc72",
            7_095_560,
        ),
        "nbastatsv3_po": (
            "5100dea8764d40d800080eee34d30a8c921c849c04d05ea45f4b111470e28b7e",
            429_356,
        ),
        "shotdetail": (
            "3828d0ba32f768087c46eb20bd30914c1570e0f10aca6dc0d0c92247b7665248",
            2_143_444,
        ),
        "shotdetail_po": (
            "e874c1319f7f8dc2e3409c5ee09f43ac9d751427adead24349bbd2bd75d9aca6",
            128_636,
        ),
    },
    1997: {
        "nbastats": ("bae418295645e4126c8d67d91bb36df04b7f47db64261120256fe6df5051121e", 7_227_600),
        "nbastats_po": (
            "b0cd04c8b58dcb87783de43c6cf14ad7011f1c11a9b3c0316d1598af1860035a",
            416_092,
        ),
        "nbastatsv3": (
            "690815bed5f67f8e26d744aa16809bd5a4d16b3a216dc737608d727557f8416c",
            7_322_764,
        ),
        "nbastatsv3_po": (
            "2d74b3c503ffa53905f7b8d0abac531ffde626b77aacf910cd31f696bd394990",
            423_840,
        ),
        "shotdetail": (
            "cd3f2576b8a87f237cbcf28eb03afb7fda4eef646e471f5596715b35795b2648",
            2_235_308,
        ),
        "shotdetail_po": (
            "0d570987ac3a54cf8b94a8ff0bdb32972cd336f92af62746bd7a719d9eccf384",
            126_576,
        ),
    },
    1998: {
        "nbastats": ("a1396390ab38c91dbb5d9533d18a479773af9002ee2b21128ca9713bcbda0035", 4_371_604),
        "nbastats_po": (
            "6dd72896394c1c22ce10ba9ce6053e10da5164e405291abd7f959744029d799e",
            390_676,
        ),
        "nbastatsv3": (
            "75c9beb763aef4da55d2d87fd5c947f54c43ef10d6df02ce33fbc308160a6f4a",
            4_434_096,
        ),
        "nbastatsv3_po": (
            "3f9fa7b506e6b26d9071634c004c9668587748b4be4d4973735da3d7050c283e",
            397_916,
        ),
        "shotdetail": (
            "c71e14d1d6e8f29cd91bfaebace4c378174ca4ab30700ee87fb51ef8656b53d2",
            1_339_108,
        ),
        "shotdetail_po": (
            "14386407411044d02e5583f3641c65c6245d2e0dadb37b7ec691b05830b6b7f6",
            120_204,
        ),
    },
    1999: {
        "nbastats": ("a65d6569bf2977e872873f790aedec326a50b0614ae3f897a29cbd7b6f260ab5", 7_337_816),
        "nbastats_po": (
            "62b1ba91ff8540cae304a57845bf957f19ac39e70355eefe1e5b3c3693cfedf6",
            438_968,
        ),
        "nbastatsv3": (
            "84e9fcd6ba45d9ff624bc7336d06362d675808243ecaab3e4221c11d73bc0fd4",
            7_435_884,
        ),
        "nbastatsv3_po": (
            "3b3dffa97c83b9f25164d50ac6498488ce7998091ae13fd0ec2c3559905725cd",
            449_512,
        ),
        "shotdetail": (
            "e92c11cf10e20d7b458753dd2a9c650ff6c8a1fb4c08bd41775cda5a0773b595",
            2_297_116,
        ),
        "shotdetail_po": (
            "5b9d7199b6eda8bc35b85faa81acae82b80bfe5ccd22d2fd00edb4cc1b3731a2",
            140_288,
        ),
    },
    2000: {
        "nbastats": ("d97398acd646055eea2d2452a3de90956b8ec10b6b06707e5633ac5eeb89a5cd", 7_247_744),
        "nbastats_po": (
            "2b88128cf20eafeba1b18a9c64f2be0d00307fee25c9c8acd421c6c965bce857",
            426_972,
        ),
        "nbastatsv3": (
            "02917169feb060bf1cfcdf4ded762ae1489af8e2b963070b2f1096206cad5517",
            7_321_776,
        ),
        "nbastatsv3_po": (
            "f71c1fcf0df2f5a9402b7bd608db72de8dd410c352624b909b171c9132c085f6",
            438_140,
        ),
        "shotdetail": (
            "09c7eb4194f8134ed0ac1e72e6773114b014f9c9eca71079bcadb69bb5f16c8f",
            2_269_036,
        ),
        "shotdetail_po": (
            "273560d01547a16c28a3ef4b1edc1e65e10317cc9c914deb4be7529dffa8a9cd",
            138_196,
        ),
        "pbpstats": ("3aff42b0458e6c0f788a853dee75b813cb2d761f5f5274c92b0f43143d5dd713", 5_661_680),
        "pbpstats_po": (
            "633169df3a393d0dd0deb818b782b558cdb24cfbaa205fd40a9f693b3bd9c664",
            337_992,
        ),
    },
    2001: {
        "nbastats": ("197e9221e36cd84c91c83704af79e8da6120ee9084e2b7fd61b7665555b03666", 7_177_180),
        "nbastats_po": (
            "beaf420cccc3022063d31840578eeb8131953cab112f3b72d9c203efbee8fa9e",
            431_636,
        ),
        "nbastatsv3": (
            "adcaeee9423c4404404bccf92c85fc8c774db88b957c6ec12df2051fb8756187",
            7_264_092,
        ),
        "nbastatsv3_po": (
            "d48daa2a2886a14b602cb1037ee0965fdc425616f33917ec341d6de1cb77bf4b",
            440_152,
        ),
        "shotdetail": (
            "2a8a136e546806a4e6f4f0a23a3353b874d3a2b5ea32bcef73bed20a4655a272",
            2_280_324,
        ),
        "shotdetail_po": (
            "032d90df63a0b5fd9a4c568a6bd2a6345e1a22afaec854697837382f8028d0c0",
            137_164,
        ),
        "pbpstats": ("401fa9159355e2936d3ce7ff45e69ac43478923f6988b4ed5c54a302475a6137", 5_613_412),
        "pbpstats_po": (
            "b1f09b56488db62cd0ec02080834d35dd87a76d296d3d8ad00a04356937a9940",
            341_204,
        ),
    },
    2002: {
        "nbastats": ("6b1c65437a657c6caf2cdcaa854e32fe744e07892bb8f511271bc9fe40de3e33", 7_224_056),
        "nbastats_po": (
            "848828e1aae7fea9da7905b070bb15249b4d5bee8da5c2475c8817e6c13528d2",
            534_232,
        ),
        "nbastatsv3": (
            "9d54187e3e120a7be83c1345d73d0e46f5bb84a3a1f4437c71ab2a26b2fe211e",
            7_327_552,
        ),
        "nbastatsv3_po": (
            "9ff28e25d92b7827efc100132963285be1c727cb6f02504541655b15961245e7",
            548_196,
        ),
        "shotdetail": (
            "81cb202ca453da71d0922fe981b44dd2fdbfb227cb49628fdb43e1a374bb457a",
            2_301_360,
        ),
        "shotdetail_po": (
            "5fa7183dc5f5a099e6f37fe1b3cce168d7686d822f319818b28e58ff81dff04c",
            171_276,
        ),
        "pbpstats": ("8b7265fbef64cddccf7bfe1fd30f9fce63656843a2dfea1d41f774f4caf4e629", 5_639_816),
        "pbpstats_po": (
            "90ddbb8a89b5a0f212f62c0e8b25af6dabb681e9bf51c6f2d1ba2fbc7d40248a",
            420_372,
        ),
    },
    2003: {
        "nbastats": ("864a20c81c09d9db0b0eb681291da78fd65db0cb50e499c4dc13f9ad494c1184", 7_199_696),
        "nbastats_po": (
            "c5810cd6d88f322d5835bb0faa1e8da38bf11542c0fbc338cb7f642e702346c0",
            486_752,
        ),
        "nbastatsv3": (
            "afa45748c3db1511c1171c68385cda0b70b0d6ff5a2e38d44b953fdde334b84e",
            7_283_548,
        ),
        "nbastatsv3_po": (
            "d0505f165899ea666eb4f82fb1a4881e0aa27b04866589ac2210fe683acfdf58",
            499_528,
        ),
        "shotdetail": (
            "558be852d48c95ec6d3ff1b6b9e172b3447cc3e56fa946caa171bfed6832f9b0",
            2_273_324,
        ),
        "shotdetail_po": (
            "a4d454a15361579de6210b2a35998de10ef2728da4ce85c9db9583c5cbf69bd6",
            153_928,
        ),
        "pbpstats": ("4ff1fcbe259143e2a47212ebcffd9ad4932031e80bf235a18aa3d08d4634574a", 5_595_948),
        "pbpstats_po": (
            "bbbf8aa4eea224efb011ff4326c61943bed6436c1d67a5fd7bd873e3d93e3a6d",
            383_388,
        ),
    },
    2004: {
        "nbastats": (
            "c5061b0adfc5d0ab4de86c3dede02d5b313669b3a4f1b3bae78a2306075abe26",
            7_592_256,
        ),
        "nbastats_po": (
            "84f426eb513db0000224e8830696a94378a5c1aeac03e7a5ce5e17ba663f1ac1",
            507_832,
        ),
        "nbastatsv3": (
            "9796c7b5175b212bfc6f5bf16ceb22eba1a16e8c4c5c72243d720cba37aa19a3",
            7_646_260,
        ),
        "nbastatsv3_po": (
            "8cd048d5b0e6562201e06539371fa854b4fde55da95896f20de3f6ab77aca226",
            523_460,
        ),
        "shotdetail": (
            "4159f7e2308f7924757241d125ddfd8784ac8b17626acf08de5d1bb7960aa776",
            2_365_508,
        ),
        "shotdetail_po": (
            "4b62555d2317e5eba817e5a59579f2fdb1a7a67b08de3ba4d8761686be899fd8",
            163_236,
        ),
        "pbpstats": (
            "f3c8e2c9de77bef6bbf569cceb1613a0f075b49bf5423b567b1077cae9ed70e0",
            5_864_192,
        ),
        "pbpstats_po": (
            "59f6e653b2436adeb914e8800c72dc082248ab0fa9cb51e07cd5260a46839507",
            395_204,
        ),
    },
    2005: {
        "nbastats": ("f6c314f719513db891d25dcd9421b48de0ef5d53fc67cd4a48fd6af6b18753fc", 7_721_416),
        "nbastats_po": (
            "fcd21eb7bbf88de950df89c953056cc4eab0ef423eea866fb27b3f680dcb4888",
            537_808,
        ),
        "nbastatsv3": (
            "c56c3e2f08e1c3a66a4774069e55f7c7bf0e738d9193ab537c7d6bbae4f2761c",
            7_570_844,
        ),
        "nbastatsv3_po": (
            "4a00b4fc582b0b6250fe1f420c1cd064997e4cb044adc04342e3e3efd76b5db0",
            538_668,
        ),
        "shotdetail": (
            "b6b10669e731b8f97f9596d5f07afbf1b11c76e3997d5f65d260c2f3e7bacc3f",
            2_325_284,
        ),
        "shotdetail_po": (
            "41f72620ef3be30df63a839955b8c80d7258ec559ef4b47b0dfd8fdd7604855a",
            167_980,
        ),
        "pbpstats": ("753f7c595d98e24195de16f0768989570b334d3b00703afeace9ae6882cec1e6", 5_802_780),
        "pbpstats_po": (
            "d50328e2ae123e475a54032f7840dbbb57474ac642c3e9a5223eb1d487e49054",
            412_148,
        ),
    },
    2006: {
        "nbastats": (
            "0d325c0df0ace9087f9cf2413f7c8970c05befc844fcf25897e48d41ad3c071c",
            7_787_008,
        ),
        "nbastats_po": (
            "eeb2360ff5a01c3f8821c34320fd18da9439bd00074549ffb429c672900d4277",
            477_520,
        ),
        "nbastatsv3": (
            "b6653696e22dc55a7af122a753439d31aee0365ef79bb9ec3c312f521281aee0",
            7_635_480,
        ),
        "nbastatsv3_po": (
            "c30ec7fc114b0eb12c0941ad20c4315dc819df6322e4f61efe86f8f2fb491612",
            483_188,
        ),
        "shotdetail": (
            "7c238aee908a59bb707b34da321fafcb63d677fc10349997ba7c1fb7ded96ecf",
            2_346_208,
        ),
        "shotdetail_po": (
            "67c6c9b506289157564665c382a4e01207a8c4d73df7fa07d106750103988772",
            150_780,
        ),
        "pbpstats": (
            "af255acb461d881bdf0d47e611482cd4d4251ccfdee804e799be0ebe97222a81",
            5_852_380,
        ),
        "pbpstats_po": (
            "31ea57674b9398d5b9c550f20f2000c230b20c58287601e2b74840aa426cb8eb",
            368_096,
        ),
    },
    2007: {
        "nbastats": (
            "875a5928d6c3267485627705805dcec1571d33c3c7ac948dd9a8d50bf2993e41",
            7_728_748,
        ),
        "nbastats_po": (
            "f31b052f63c7bf223ccb7be35cd5c27c1541a006054e69b2746c36a28a5f04d8",
            515_464,
        ),
        "nbastatsv3": (
            "2da43e84b9500bc6d0aea617e89a696f223627249bdbb6f30a9648c1a2c8f963",
            7_619_916,
        ),
        "nbastatsv3_po": (
            "03cf174378cc7b14873fa6d880f7ff83e731d3da398a6f1b6e2c7d5034220bf1",
            520_688,
        ),
        "shotdetail": (
            "067489fce1075f51cbce32f7b59a2f5e2c406a95d8f46f830a0a492677d0ceea",
            2_406_988,
        ),
        "shotdetail_po": (
            "364decea7800b75b7f5ebad7cd1cb996835ed08f4759f05e9613a6f0952ff27e",
            165_564,
        ),
        "pbpstats": (
            "3d683b9795c0fd3ac0f86abf6110fecd1c1537282d0ecea76f5e449450380e16",
            5_847_516,
        ),
        "pbpstats_po": (
            "ffd80e2a246aac7744b741b8ce64251290b12613c5f0705bc053434f9ea0de03",
            397_144,
        ),
    },
    2008: {
        "nbastats": ("09e486dbba7d076efce19f677145be990570c71c71884001e061a20d936b8438", 7_701_548),
        "nbastats_po": (
            "2cbbf6cd71a9d6cd7f5daf050a6d86fbca30436901276d34b86c407565d85204",
            514_048,
        ),
        "nbastatsv3": (
            "dcf8dc95190f722d1a724bfdae85a4222e6b705e7e145a5fa7e48b7785d587f6",
            7_594_048,
        ),
        "nbastatsv3_po": (
            "2f4238327171a45e25f9a27a0736f78c2a76fa7088ca50e2895c6b86a50ea5f8",
            519_284,
        ),
        "shotdetail": (
            "4cb881e5393893bce7c672c6f2d2839a6f19de478b6ce27fcf8cf75718ffbe3a",
            2_398_396,
        ),
        "shotdetail_po": (
            "82a8411664c2a5d160f7bada314a03986dc0716d88d766e0fc01de492a838e47",
            163_024,
        ),
        "pbpstats": ("6f85bcd99c6263ce086f29f6d5a96192567209bf415f4581d716de2741f25c84", 5_805_356),
        "pbpstats_po": (
            "df21446f20e1aea25cafde6c51067f59d481966f296757313f5b4c56a649e499",
            393_148,
        ),
    },
    2009: {
        "nbastats": ("2c682e8c30852b3bf2c3a9fa40cd3fb5721fa46a7659aaf9d321aca5187974ed", 7_770_244),
        "nbastats_po": (
            "ea49e34ad4d436898c0cc07b7b0d8ce77390b104a1d2e59621286ffba30a7b04",
            499_972,
        ),
        "nbastatsv3": (
            "afd54eb8508af5d38184b2d123121affc9799d19daf9be2108b43671626e97b0",
            7_674_012,
        ),
        "nbastatsv3_po": (
            "3687e9c939a0121b4707dc2ec04b680eaf2fd535980d9c11db639f0c33917aa8",
            504_028,
        ),
        "shotdetail": (
            "4f8613a0a4842acc6363a9f64360738e212ec2ca1f8f9423412e8f4e69cd134a",
            2_426_968,
        ),
        "shotdetail_po": (
            "ba7d05942040bbba056dc37add61ba9a3bb5cf625c1694ccb058108595a0e9ca",
            158_552,
        ),
        "pbpstats": ("71dc4a2a46189a92facd445d47df39cc938b031d966dba24a5fb28971747b6f4", 5_842_724),
        "pbpstats_po": (
            "735cbd54c51c4f13b68614d916936f4c781025b061ac1f51b752fbfbdbab897c",
            383_680,
        ),
    },
    2010: {
        "nbastats": ("1603a3fa2a6b1812adb60c5b43ef5ed7602522c9fcec2569a4d2caaf1fc75f67", 7_833_200),
        "nbastats_po": (
            "2544678874e1cd13f524d799b6b24aebd45810676d8fe5d0a9427c90662198c4",
            497_200,
        ),
        "nbastatsv3": (
            "8cea2fbdaa57261b7adaf1f439c9b050b70d68c6f645c21209b21f0bcd8d71fb",
            7_849_172,
        ),
        "nbastatsv3_po": (
            "ae8a3049ec4adb901294cd00095fe057d5e692a7e89b72b03a73e9731bc4ba74",
            508_116,
        ),
        "shotdetail": (
            "e8a42d4fede746bb30abcb9df99e489af12f90499475554fdd821c3bd9fe6f2c",
            2_529_752,
        ),
        "shotdetail_po": (
            "0f553e2c0923003803b9717431531ec0315037a60477a2aada971745559a6ae5",
            161_544,
        ),
        "pbpstats": ("078bd0c14be16bd4036dd2c5a71817c83218f23e398a330e4b3146096316b61f", 5_869_320),
        "pbpstats_po": (
            "c82d44c3bad3028295438a0bc81bbc323c1b3081f9e29a525b6604dbbfdfe85c",
            377_204,
        ),
    },
    2011: {
        "nbastats": ("f63584e1f7b22d677fdd74bafcce736dc6eace00bd32e860ad249749bff0d8e9", 6_244_336),
        "nbastats_po": (
            "89744c89b13c8ba8a1a3f343eed944edc1ef4c126f3cb61239eda36ee040d894",
            512_140,
        ),
        "nbastatsv3": (
            "17d12c3c560d8a44a656e55b1e904d8028c5658f0c699df6f6b4441af40f1a41",
            6_284_896,
        ),
        "nbastatsv3_po": (
            "e902b59290c5fb327e15b63f31b668df78bb4d814aebf8306429c49f1441bec5",
            526_328,
        ),
        "shotdetail": (
            "15ba3f10dd8ac286a557fc8df6116a4a2fd6ca3b66c1d1b353b650e2dbe69f1b",
            2_043_684,
        ),
        "shotdetail_po": (
            "889480934095ba64a306a6032ef6ab3c6d4e33b1a388757239e016b78b6a61c1",
            170_760,
        ),
        "pbpstats": ("272995c5b8a00de4ef57c2793d3b95845a83acbb330571127796940e8201cd90", 4_692_860),
        "pbpstats_po": (
            "bf209f0eff4b806dacd8495443e0c9ca3731773af4a0264ec8b25ff7ceeb295e",
            391_152,
        ),
    },
    2012: {
        "nbastats": ("debf24484f7c68adaeba0d16c76efd464879cdf3d042fe9a9df7103e79c3f712", 7_805_676),
        "nbastats_po": (
            "0b1802af3f3caaa97ef6ae394201fc56507cf812d6dc047770b19d896c41ebdb",
            529_880,
        ),
        "nbastatsv3": (
            "35544361ed9c850d55ea6d092d7228a44398d9547c35b69f2de7b4581f9e1436",
            7_749_740,
        ),
        "nbastatsv3_po": (
            "f9ec57ddf67d172e1f8f48cff4834257fb8dac0bcece1c476f197d5d9547c75d",
            542_692,
        ),
        "shotdetail": (
            "c626b0c04e6dc425fce11514a7a86e60dc1261565a1fa8b289f9bb31ff62c5a4",
            2_552_452,
        ),
        "shotdetail_po": (
            "cbe6de451cc739a65f3ba4344606dc72c61738d66c98dacceb0c4f2243ae523f",
            174_108,
        ),
        "pbpstats": ("3d646db38f684f8fdbc69f36715b74f2e15841ea1903c26f3b7878057d6f7179", 5_850_800),
        "pbpstats_po": (
            "bd5847a8dccf37e123bd123f0368b8e13304ea02c19b0a7404b9b39a421f22d4",
            402_056,
        ),
    },
    2013: {
        "nbastats": ("9a75bb65e46176d98c523c471afc68c6584afbe9e785d66b433e9612f821f18f", 7_977_376),
        "nbastats_po": (
            "e5be228ad464792651ee97106babde22304fb485eee732693664e64f9c37fac3",
            556_092,
        ),
        "nbastatsv3": (
            "c9c070f31126eed1336ba2cffd08af9888fa2829ccdd3069b588ea49f79eac59",
            8_007_752,
        ),
        "nbastatsv3_po": (
            "ceb96782f30495c941c3727f32607081afb3e8e992f215e703647486d6f1a5f0",
            570_284,
        ),
        "shotdetail": (
            "de5098ccc7cd3f95c128f77fb29e7c3fcfb1987b368e93c6e121a03fbecb2de0",
            2_584_176,
        ),
        "shotdetail_po": (
            "f09e28497ba816acb7ede3f2ce4e5aff2385298e57df60921e067c6a83bad2c5",
            183_592,
        ),
        "pbpstats": ("484ee36310448cffdf3e4ec0575d3d70d75b71998f34d70b6468273ec8912fab", 5_980_396),
        "pbpstats_po": (
            "9b77b6c052eb1d321ae2effaa27980eaddd010690287eec1444e3999d856a6da",
            420_940,
        ),
    },
    2014: {
        "nbastats": ("f6a48f32ed7887d6e1885354a9e46b8852040a9f9ce344eaa18e634803cd2eaf", 8_024_656),
        "nbastats_po": (
            "64ba3e501eaabac0d158a363d0f5ae725ac3600a31bc8a0b7d715e31e4cd09fd",
            540_792,
        ),
        "nbastatsv3": (
            "76a5398235900fd5b914eaeb1464e76fc05517184d04c503404a16a44d14f741",
            8_073_464,
        ),
        "nbastatsv3_po": (
            "ef116defaf9b87275fc9ea4fe9562072be97626850450181ee460e3f5b52c69b",
            553_280,
        ),
        "shotdetail": (
            "e2bf753050854e1eb99f6d5c5d690cdcfed4adae216726d330ef6adb3cd21513",
            2_588_860,
        ),
        "shotdetail_po": (
            "31f550c654d8ebf84c07ff6ebd7c3a9b1a229c725f6358ea247565e79e0c2931",
            175_796,
        ),
        "pbpstats": ("01b4c0237ffe9087d43afe211eb72caba1b1a679933fb503c7109ea28d7ac4fe", 5_969_564),
        "pbpstats_po": (
            "cc34880fc5d1c2b513ba3ec70f737b0ae8a98260d25ba3383dec263d91bcd750",
            410_844,
        ),
    },
    2015: {
        "nbastats": ("217087b27259e34ec9c82a596335a36ce6580e5f9129e186e6a1b4f0dc592ebf", 8_307_212),
        "nbastats_po": (
            "22c51b2347c62bb68859e65db3f34657933cdbebfc29797d33c74bd93f527211",
            568_364,
        ),
        "nbastatsv3": (
            "7bbb1e8a1512dd2877be97cb73d990c424a2f7488137ca5d7a6285e2afea873e",
            8_278_740,
        ),
        "nbastatsv3_po": (
            "14c5a5577c9051c0c4e825e33b130c89dbee581e45f29972ccdd6a9f2a2c3e91",
            575_984,
        ),
        "shotdetail": (
            "ac48fad67cabf79f8a5a726aa55ea4a8c793a85eaa3835d38b46f2d0e37495a3",
            2_609_520,
        ),
        "shotdetail_po": (
            "013c10bdb44f668c8cda755079a967d25aa5714532b77dc70401e5f4bf14e333",
            184_616,
        ),
        "pbpstats": (
            "43470995870cdaea1eb727dcb03909c47bbf549e87abc2f286f32297b011a56c",
            15_103_876,
        ),
        "pbpstats_po": (
            "a7a96740cf82d2e439ffb81186a707115a42fc56677790fd08273b42f48f7c7d",
            1_118_824,
        ),
    },
    2016: {
        "nbastats": ("fab9222699fd126e24a3aa01805013ad73a84aafd06f01b8b69f3f9f9b130d0f", 8_341_720),
        "nbastats_po": (
            "ab3fb00678fb97c53dea774d64eddcbe3cf606f6a0610bf22f90f45ad4b08e6c",
            522_764,
        ),
        "nbastatsv3": (
            "6c94890f389abe5af085ff19a26a80e7fe0d205c55dc201aefaa078a887540f4",
            8_323_760,
        ),
        "nbastatsv3_po": (
            "ab6a8f685ca5838b23699939aea5a47903bfe3d6fa9950b58a78a6e9a31d503a",
            531_364,
        ),
        "shotdetail": (
            "0681285a0bf08a1ef84b24895d2a4bb709f2d192ba9134e3600567c593dacd96",
            2_643_128,
        ),
        "shotdetail_po": (
            "36606843e458f2e4bf631cdd877b57592cf27b7b395598bac5dcacda1d1e974d",
            170_460,
        ),
        "datanba": ("1efe3f2ff99676dcc3c2288b9a345b6e287794fd9180c36c20c8e6661dc88d34", 7_531_600),
        "datanba_po": ("27c3d40263a213e4a723c9bb15327a7652837882696fc6d3e30f1a769fb7882e", 482_636),
        "pbpstats": (
            "be3c77ff3c384c062c44d24ed995040db817233a1c1c955ee80b88a243e71e2d",
            15_193_052,
        ),
        "pbpstats_po": (
            "978aa4840511b5c39953109ee38bbb27569ed72e6af22785ec24082b4230878f",
            1_034_568,
        ),
    },
    2017: {
        "nbastats": (
            "efd8c7139acb737ebdc76e0b98b118cb6152caffc0077cf2c7b6ef25a580e50f",
            8_361_064,
        ),
        "nbastats_po": (
            "a01469513826024a01a84c112ae01ddc79fc5829cf013f5f43395aa850aa81a2",
            544_912,
        ),
        "nbastatsv3": (
            "e9fedc33337e6a34dc4373bc5138e742e6bbcf09477b34568d79588dead7e62c",
            8_371_044,
        ),
        "nbastatsv3_po": (
            "e12f876c8f17e44775941440ac936c018a3d7a20fc6740697ef3a7719ed2fa7e",
            554_416,
        ),
        "shotdetail": (
            "a62d25aa9c9190477f350f06a9a2d808c7908a6720786970319a3b28af184e81",
            2_719_384,
        ),
        "shotdetail_po": (
            "1a0ede5238ae0d165980e7b90d01998a34f93f3f94dfa3abb5e63135c9307a00",
            181_436,
        ),
        "datanba": (
            "14a2a3ceb56cef387d61dbb794bd94899343bee79bd21201bf9e2c6c18ec1707",
            8_938_852,
        ),
        "datanba_po": (
            "9172db6e1317d100877dac23e16ef0057a016c64f6e7cd95e98927114c62a0bc",
            588_388,
        ),
        "pbpstats": (
            "214e5f4e0f0608b49ea90eccaf101ac1bf221fbba07db6e7ea954e47071d366e",
            16_631_168,
        ),
        "pbpstats_po": (
            "45c11741a3649dfdf076b8c3a1ae43ddf43999a92f46d082a90fcb37fdd4898e",
            1_082_008,
        ),
    },
    2018: {
        "nbastats": (
            "b5416e7d270011970e7934de0cabb41cf75c16f48b34c2b035e1a96760faa407",
            8_705_484,
        ),
        "nbastats_po": (
            "1ca4fe50e6a06c8857bb4a3bfb54452b4a20fbabc1fcef095c2f984358bac5f5",
            566_480,
        ),
        "nbastatsv3": (
            "a8c05607863b0bb0da51ed65fc89866cbb5c1954f7951ce00ed05f2ad178097d",
            8_680_224,
        ),
        "nbastatsv3_po": (
            "8e63c35c64b666599a74602b9156dd9eac5440160d950bea83b31d8bef3d0685",
            578_480,
        ),
        "shotdetail": (
            "c658890976559b69dff44ed08352baf64b935514506e726d21f34950ad5bfe9d",
            2_814_056,
        ),
        "shotdetail_po": (
            "78e544cafb228c8d198fd6c55f16617ac746c7a343f14bb6df47a233028aaace",
            187_400,
        ),
        "datanba": (
            "3bf2e855a594f8d9bc6e29515bb9ea5b0cd6c26ececf2832e4fb27c92053c856",
            9_358_052,
        ),
        "datanba_po": (
            "708fa511b5f330224d0450d5fc09164690b993a6e068708c1e30cd187b9bce09",
            618_304,
        ),
        "pbpstats": (
            "a691620a095f74736d157a6a0d5db1f52d54a994dbd7c0089f1c35d5e15e5547",
            17_085_516,
        ),
        "pbpstats_po": (
            "a4fab2be0b8990fbe70c3ea4056b264bcd73e2b3c6172d2eaa452d2d3536ce3a",
            1_125_188,
        ),
    },
    2019: {
        "nbastats": (
            "06c53b6e42be2698dbbf550260f46f9ca51ad495fb8e9964a0c24473a3fe7064",
            7_504_672,
        ),
        "nbastats_po": (
            "888a4227769cd9f519fb110223b757f33e02759f853735b5d02ddca3ec911731",
            558_696,
        ),
        "nbastatsv3": (
            "3fc651e4c294e231723fa097dca2cf938dd868ee2b9a6111f22ab9c0728e89dc",
            7_529_968,
        ),
        "nbastatsv3_po": (
            "f0e09f0815e489f1735914426a240e5b647dc7e0ca1812cdde39846e830970c1",
            574_464,
        ),
        "shotdetail": (
            "0c6002cbc8bc379ecc0a2e0f57defb2e9804be8240aa0234242002ec5dd124fe",
            2_417_916,
        ),
        "shotdetail_po": (
            "9d2a6772c09012033101e3e70d6584cc3d97894b156bbb3c5979dfa66a045411",
            185_492,
        ),
        "datanba": (
            "6b0801fdef9b3486dedccf8f3f86bdfae128f01e7421bd6a05b79df72766af5f",
            8_070_912,
        ),
        "datanba_po": (
            "cd0eeb81e076b191c6aeb9bd2dae6ff05eb4bba004b6987ebbe21d5c45ba3bde",
            611_808,
        ),
        "pbpstats": (
            "68c8f6a37c6c61ba9927a705d6fb9662bec8065da6b853fafac5472248223c56",
            14_453_712,
        ),
        "pbpstats_po": (
            "3d4b0c5a830967308170ef23678be6d9d0661a29e4571e1f50a91c1347487767",
            1_022_016,
        ),
    },
    2020: {
        "nbastats": (
            "40a1126ecf66c4068c994d9a207040d0a62e40bd4634949f9b199b86bf5e79af",
            7_493_576,
        ),
        "nbastats_po": (
            "b92b6f95d534970a18285b888540ac87bcffb8bf29da9be49e943e891f74cf33",
            566_280,
        ),
        "nbastatsv3": (
            "8bbd2406d741f8247db9eec222bb1655ea699edb60907d3851a048b8ea7a798d",
            7_511_996,
        ),
        "nbastatsv3_po": (
            "dca8358956e9b91ee47ffc562c446e212e228dc1071fdd201e4101325ab4e46f",
            585_440,
        ),
        "shotdetail": (
            "02916ac0a4a0c8dcb1e115ed08ddb49b360305f98f4882c8933a2998b747487d",
            2_456_200,
        ),
        "shotdetail_po": (
            "d57f0075849a208ae2dc10e88016e0c7196c348d525929063dc07f2908dc4aa6",
            194_744,
        ),
        "cdnnba": (
            "e45e1b4a70a33ce93525c58f04362b6c275f7e514789772d4a8360f22a13f4f2",
            15_548_680,
        ),
        "cdnnba_po": (
            "b2e04db1d6a9110241152871adb4787b758a1cc4c1fbe55650830593f2bc9322",
            1_183_336,
        ),
        "datanba": (
            "224aa9b4ed3436d0d98dfbe9933ae9d6994802cee4870e89568a20db2de147b0",
            8_069_236,
        ),
        "datanba_po": (
            "5825e12cfc4298c3cf2cff12488b70285f9d3603a209b9a094bd81b9a2f75d1e",
            609_860,
        ),
        "pbpstats": (
            "a582a23f93f6fcd110b7dac4a42e297d81cfe3c42c2ab0bc67275978f420e130",
            13_679_676,
        ),
        "pbpstats_po": (
            "7146ed14ca82f38cd714a871bf26a1078c396febaa3ca8ac36389739ad11f087",
            1_043_160,
        ),
    },
    2021: {
        "nbastats": (
            "549915410733f799f61ff54c18b69185138f61f462b9f82b8c17dd5777de3780",
            8_575_520,
        ),
        "nbastats_po": (
            "693f67747102576b0f80cc005b5c68d8e108c12b8523162ce06c4e09d5314281",
            580_896,
        ),
        "nbastatsv3": (
            "f44ec8a4a9864732fca66943ae4d06a06ef98ba3932571c15a23ecae644f84c4",
            8_567_128,
        ),
        "nbastatsv3_po": (
            "8ce37e2144c61b482a5ee4e6386d7ce9f15bde1d1c25b919b6db985505e3754f",
            593_612,
        ),
        "shotdetail": (
            "5b56b6833d179fdef9c76223064c7923717b1add83570becf494a3f1d0a785f2",
            2_791_576,
        ),
        "shotdetail_po": (
            "ca4b2fbecd3f7de3a9a7c80798cb21146fd78e4da03eabcc85de743197015fc4",
            192_084,
        ),
        "cdnnba": (
            "0c116aff50b829de70902023f108ee78c0f44bec569521ebf1fa292e01bda28f",
            17_660_924,
        ),
        "cdnnba_po": (
            "942eee56d0afba2b0b3934d0d3eff93d85a56f7889abc12f58ea1ec5705f4afa",
            1_199_840,
        ),
        "datanba": (
            "f7a900e058b5941456160105bde035240133219354f5b4540b7398760a3a8e4c",
            9_196_044,
        ),
        "datanba_po": (
            "1289d417d10bd8eeb03885640a17fcfbf4e01aaf270af8890216aa8386f41072",
            636_936,
        ),
        "pbpstats": (
            "e9969cd6b5c00e42ae93307a8aa577322be67f38a8bfd60143747ea509cc4e6c",
            15_615_952,
        ),
        "pbpstats_po": (
            "fcbd9d69d458fcb45ea23a57451b4cd4cca0bc8c2bdfb50b9c7a6fa34936daa6",
            1_051_588,
        ),
    },
    2022: {
        "nbastats": ("46fead1357db9d1e56ed8158c820fe8e65e12c444151448c4e225889296629d0", 8_551_312),
        "nbastats_po": (
            "512c600cb21b8fce1b123cf709c07e10902d7893eb3185a6f5ebe93db0447c87",
            559_312,
        ),
        "nbastatsv3": (
            "42c24abf0abbc0ccef00addaba4b8c76df230a0ff3c0e5b301353307941fd04c",
            8_640_724,
        ),
        "nbastatsv3_po": (
            "de43f41ac4ce2d7a579b5cd933f980e5413313ec8b5da734cc9c36d1bbb2bb3f",
            573_940,
        ),
        "shotdetail": (
            "62533f4e444ef0fc3354cdf6bbc04e249eb14ba9f444e6cd247c3e95d235e46d",
            2_792_344,
        ),
        "shotdetail_po": (
            "9e3137fd28b590d8c7a446c286500fc01d786e483b51fcc85f461d5a89cdbe37",
            193_132,
        ),
        "cdnnba": ("de895e3474365fc14b028f514eb0f8c9c1503b95d3f1a5aef5a408305ddfb41f", 18_705_272),
        "cdnnba_po": (
            "2f20055f6d7d54fdc74fb910ef8db0901166fca3a701a2a4f50448af3a32298c",
            1_218_416,
        ),
        "datanba": ("8be05e5ae4b598b115ecfed8d4c9cef5cd324a21d6383bd8dd185401f2ebbf69", 11_310_412),
        "datanba_po": ("b112928125780366f9b4dc40c06d480b64e738d8b3c797a37de91eb87a1540ba", 743_948),
        "pbpstats": (
            "a4847be1f5adeda20453b14cfcd7e67aaffb85398b00bdacd15ae00b3f91d710",
            15_206_248,
        ),
        "pbpstats_po": (
            "5f7cf15db7978cd553871e884253a6c69d981ad840e9b2261d828c0e514802c3",
            1_033_288,
        ),
    },
    2023: {
        "nbastats": ("ec0029c0d45a90b769d173010f60b73c6c8866acf1d4d914a72476373ce3a913", 8_480_776),
        "nbastats_po": (
            "8fce0780f0a3aaec00b84b93457edd8562cc34ccaa64a01db2f193f0048de8bb",
            536_072,
        ),
        "nbastatsv3": (
            "3a6976219b87fb50cecf8b2c54cb2af110f2f013ed8368d694035806802c8b04",
            8_622_472,
        ),
        "nbastatsv3_po": (
            "7ea0923674e736051a97c6d4e6726913564a225d800947b25b8d27f0e3eb672b",
            549_760,
        ),
        "shotdetail": (
            "303e71f967c199568b345cd73a75e595f1f99532cca3e6ce59afb286b63f840d",
            2_812_692,
        ),
        "shotdetail_po": (
            "36d6a1794c2003ae7ca4a27978956fd0385aa2619d4e35f2b32637554191fdb4",
            183_112,
        ),
        "cdnnba": ("33d49fefc809f73d5d6cbad6d1d6690e0df6c89fe2b5a4d814ecc9ea4df6101b", 18_598_380),
        "cdnnba_po": (
            "5c347769636d136504a3ccb028417333edc7a67ead0aba7e61ba5bf6cc304685",
            1_160_972,
        ),
        "datanba": ("c82be81e532b3cc023a5646ca427e2ca35812f96f1e685ee0b743aba1839bc1e", 11_196_452),
        "datanba_po": ("1198adbf2c849aa3868e7e17804840cbc9f8b91f37916ef108f44c2f2219c128", 710_044),
        "pbpstats": (
            "c4eff1692da05ec83094a056aa8d773fe7965f3d0aa7c01d1b3dd5f50a0e3fe8",
            15_029_304,
        ),
        "pbpstats_po": (
            "e561465e5fc0c0513c2bf2692d351b27662ee9342c0fd9bf5da7beda38444b73",
            976_520,
        ),
    },
    2024: {
        "nbastats": ("8f370da00ad0a6d4157921bd161d56ea32647a165d906516f2b36384a6a4989a", 8_583_784),
        "nbastats_po": (
            "19c243bfb63305f8a7e5922f37acb781d587c2768493850e5fe852c901b8ce72",
            581_156,
        ),
        "nbastatsv3": (
            "38fb8bfb43be8db3d47576600f32f25d89cc3cc05ebac77a51f4db42faf0b841",
            8_781_060,
        ),
        "nbastatsv3_po": (
            "9995c1d4b14eae69a75294d9e20559cf515d54ff8c2d3167aedda4b4de5d2cb0",
            599_168,
        ),
        "shotdetail": (
            "950100f9c84fe750ae2ac8eaeb82d24cdfb9f60a9ed04ceaa66f64789d7c216e",
            2_832_144,
        ),
        "shotdetail_po": (
            "2a972625db433504486d837c38c917146da269939e6d984b8024f148d3d79507",
            191_548,
        ),
        "cdnnba": ("35a82e6b29821adb22b8474dea8c51e08847d8e00690d1d5ffde7d000e0087d1", 18_886_652),
        "cdnnba_po": (
            "065798b27908f9e16d8f9b6f19f429d0a798d98ce67aad116c9c9b7786f801f7",
            1_255_524,
        ),
        "datanba": ("79f698e66439e3e43bdb6299eb4da7897b5e007985193350da280c8a4ec76e60", 11_344_636),
        "datanba_po": ("62068c9b16aa789e90d395ecc7891ad853f1566968ebc280f9d5f3d39f22b855", 760_372),
        "pbpstats": (
            "3e124793cc7fbc279627926e207b634fd593e5b56a69b8d0324f21460913c5c6",
            13_739_644,
        ),
        "pbpstats_po": (
            "c41f2ae7e577d117694b47da67ad0b963a554eb0640e9fa7690c16781c4b20a2",
            433_808,
        ),
    },
}

# Bill Mill team and player box logs as (sha256, bytes), from the issue #51 register.
_BOX_PINS: dict[int, tuple[tuple[str, int], tuple[str, int]]] = {
    # 1996-2000 (#491): Bill Mill partitions by ending year (1997..2001).
    1996: (
        ("2b89b06133e057facc82a5585e9f24e7295e4cefeb31e477e52c7ae012560bc0", 145_707),
        ("72f975032294693a75c75319ed664765e591010038b64cfc300f6ad02f91054f", 1_367_691),
    ),
    1997: (
        ("c9e91c355f0a69530698d4f03cad0a97c5e4b95081e241d656acdfccbd43a60d", 144_635),
        ("bffc2f5c0e5da60028b23455d8c69dc466062d338b95b4c07390763f8a7bb1a6", 1_377_193),
    ),
    1998: (
        ("eced5660967339b19f9470b95160d3dbeadbc7c959381e47f19dce3cea78dbe3", 102_548),
        ("265856517815fc03e8d8e22f7358ec636b73acab10030afc56217f8b7145be37", 913_198),
    ),
    1999: (
        ("74d9bba49e7c8b4e6c3af708258f67af3bce115200d0b2ae5f94e24398040c2e", 145_410),
        ("dfb4fd4072244befeb9effa9629e70bbdb955b36513bf0757ebbb98f2e1e82db", 1_365_961),
    ),
    2000: (
        ("63806be3bd0aef768ed4c31058713e5809ec5b93f84a5c8dfd546cc9e4f0b3a2", 143_016),
        ("50c4a7f4c0caba794363d21703aa09d1cdd6bda1fd39f784a7425d16719f7f4b", 1_351_465),
    ),
    2001: (
        ("2b3ff428c21fa77bef94e777aaeaa8a9fb3667c72eba5956884a541588b9c43d", 142_965),
        ("62d57e9ce5af53922449ccd152f523bdb703a5be2216e70819414a373b0d7d94", 1_341_776),
    ),
    2002: (
        ("c2fdc099f71e2eda99f64825bd496fb87288f89fd33095106d0064faa40c8137", 145_139),
        ("4df5091b79d4940433bb349650a6dc03f5d92d76a9c1930fc93603d6dbd53965", 1_367_996),
    ),
    2003: (
        ("37317de5a137631fa2df1ef7276bcccb58d5e8b696d4bb75cefda28af7cb33fd", 145_681),
        ("7a460750008ca8f7be62634f43572ab9c8cf8101f2b24451827b4fb1da9652b0", 1_368_214),
    ),
    2004: (
        ("542d70c7a535ed628e36c3ca40272ae70965f700d64f5983fd98c27909cc2123", 154_216),
        ("83662facc36fef3525acbc1b17096658d764a67a88aafb48947d044419d9db79", 1_480_311),
    ),
    2005: (
        ("c460a8d6054c0d61096191693c3c86aabb9d30f3e010fb1e50d2c6d31aa856d1", 158_839),
        ("315c603c625f5a2b6123a48ac32605442dc3ae2ad3c92266310f9c080a9eacad", 1_517_686),
    ),
    2006: (
        ("2579eb3e0bf3ce0c7342ade5d50d001260925501b6cadbdcfed0020576b66c95", 159_592),
        ("bf594dbe485a0ee29e529199e46316ab85f96ce1644c638bd423262f43d43b4b", 1_547_359),
    ),
    2007: (
        ("dad17a19b2c97fa8935756568b48b9a46b7271a820efaf512502f4d2aaff6473", 160_818),
        ("dc2f4393e6342f822649e37c06ecfd469c1e7df3369146d4ded4bc1e8b95b022", 1_576_640),
    ),
    2008: (
        ("f4369f6e16ab5302f7eb9ce8deea16dd2494b51332111ef0da9b75148b94f60a", 161_287),
        ("89b6f3175fd3949f47cc630ef92c5483911b17461bc5edf3f3e9a92c9dd27b3e", 1_541_311),
    ),
    2009: (
        ("22f95aaa23fa7a649c60913715d95b6bce7a69daab90c9df8886823586cec3fd", 160_022),
        ("2fa6eb61cf0c46a5f80e565cece0a240d3de31a50b1fcd1734a1743f22a3ade1", 1_546_436),
    ),
    2010: (
        ("14febf00675b74c53f3e7d76383fabfb5128409ad85a9e800b17c973d5186b45", 159_888),
        ("4bdfd03b37236c054a7282c2e9fa5685e8df4368abb69645657c39ede897416d", 1_564_330),
    ),
    2011: (
        ("ca4099b5aa73b15eb71c57af2b33ea41151d2333517a42d81f09c18f9943c184", 130_771),
        ("e4e5effe3a2eaa16327b7f3bfd373c70934b52d4f477386f0b38cf5155d53734", 1_236_660),
    ),
    2012: (
        ("281491dafbdde0b1f05e7ec889a7c23019da3598cddc61fec047fe1ec7e308a5", 159_432),
        ("aac022ae62eb7413d84d5be2766834ac2b71b14207eec01d4e57226db98b5401", 1_601_083),
    ),
    2013: (
        ("068d32966fde965a7efd33e318727106d17828e8537e88a164f305450880c1f4", 160_756),
        ("988bfdf665893ea87aa7d72af02373255ae9af1b414870bda799ba5d539b9673", 1_580_395),
    ),
    2014: (
        ("9c122bd1362c0911b5b47cd5992d97c74b6e8060b6a3a09641b0a085c6e70d8c", 159_901),
        ("8be6e39f9f7431015b81795c20aada4d475a3967f19ce70b05bf6015377ceb4d", 1_601_065),
    ),
    2015: (
        ("86e7afe4432057aa3775f03fa4af7bd24704b289172a364d5551e6e527d4e043", 160_008),
        ("6875ef5245ee653fb0c8cd2257d09eba81d0645a564c5a57b0693d3be52b9c0a", 1_616_455),
    ),
    2016: (
        ("5f437d5802e09e87dda9ce2fd5e73db189d061222cbc9d6e82625862b1d6e950", 159_695),
        ("98a0ca9890ea831276059cadc837439372bd7b613c7d6b5a51ca6380554c8827", 1_589_918),
    ),
    2017: (
        ("09ce5a1c9ba0db8c3dcd9a79df1dd070726fcb3f8a4a1951cef4b9df3568ee88", 158_915),
        ("c85d95c9516468aba14d4afb7de9ba693754d3fb407a529a89ca0ee35af48611", 1_618_976),
    ),
    2018: (
        ("e8e744d71159206a88be82bec62eeeefe54bd8083b8871158af643d1c9c17076", 159_551),
        ("c47e47e027c63271cb5e52d85bb7b5855ab338bc176b71a0327f9870d3d0b844", 1_634_095),
    ),
    2019: (
        ("3bccb3f6d1381d64498172e81afb796815b072b8edfc357fc602a8ef4e9bcf53", 149_363),
        ("33b2b4be41b9f26a3e249f572d936a341f2a2165e83461267b1a635e552e7200", 1_492_805),
    ),
    2020: (
        ("7d5289ca4eb37a692980e1b69d91a967d85546d6203a3a1721311bde596e7713", 142_782),
        ("e162c06ebf9d1bf19c6cef955142f24213e602c632823f045a39958e76eb95b4", 1_458_632),
    ),
    2021: (
        ("ebfe309962d4d6c31550b25f4d2816d341946f8c2d6e58246faad237ba63f99c", 158_877),
        ("6cea151853bbd901b84ddff93100eb571c6f8ca73d7124bcf0d127d6a06deb0e", 1_622_132),
    ),
    2022: (
        ("bd3b4a9f745249c970970beffd27813ce2ed7e235a9df20228fde042535a6c43", 157_942),
        ("5f378f06b35f36bf2aa928d2fb77c4d14ed87a4f43161f43b4e4de30c601638e", 1_608_541),
    ),
    2023: (
        ("25abfb7b0d94034193c7d848515ff8b70346e7fe07cf26694ca4936bc4b332c6", 160_365),
        ("73ad4a13099b63e3ba4d3bc3d8b2da0b400aea556b265af5004fc1a17452e851", 1_637_665),
    ),
    2024: (
        ("eb3d357ecf0914211c3d62bfd56a020fd61c4853efa925949a4ad9cf0b570397", 161_071),
        ("e974d0e94025b1bbb00af90441f943938230122304c9677c850dc134cff1d3bb", 1_651_318),
    ),
}

# Bentes regular-season and playoff lineup stints as (sha256, bytes, release asset ID).
_BENTES_PINS: dict[int, tuple[tuple[str, int, int], tuple[str, int, int]]] = {
    # 1996-2000 (#491): GitHub API digest+size+asset id, each also verified against
    # downloaded bytes. Ending-year files 1997..2001; 1999 regulars are smaller
    # (lockout-shortened season).
    1996: (
        ("5eb268478961bfc0d97bcdcca319b5c830f7348cea2766f12fd5e03501610239", 898_797, 582066168),
        ("3d0677886fcaf303e7b049f8110cc68226ad52d63e92a2b5be5234cb3c9dc2d2", 68_701, 582065043),
    ),
    1997: (
        ("b6d7d5b488f4702856648d062079223eeb287e9b09065cc3d68ae778ddb26ade", 965_935, 582066204),
        ("ccde29fc54e46a06d65c4d998e6377b358371a8dacef4c2addea78a32b1d4eed", 70_357, 582065088),
    ),
    1998: (
        ("d2b548b36d4eef6b1c286b19b039879628166a96ee598e24a5eb574a7083c41e", 598_067, 582066236),
        ("58c707526cb66d912888776b30a9569ebab4e4391ee10e18bc42088303749de8", 67_333, 582065127),
    ),
    1999: (
        ("8d8aecce123b04765537d9020c0dae57e7c8cdbd018175406887c0b9f4e6bf84", 936_107, 582066272),
        ("8a0d4cef6a0df515269f36960c2ccc175dd71f2c2a22e73fe9fa0c85688cdb0b", 69_729, 582065176),
    ),
    2000: (
        ("04d3c038c78bbbedc93977b18d0e6322ac10f5c560b6508dd4049b235fa8be4e", 914_439, 603727807),
        ("97fcfc554b1dbf6a20f3ea038ad79256662470a9aeb4c774b3a8a5047c0501cb", 69_356, 582065213),
    ),
    2001: (
        ("d4cd62ce3eeced79d39bd767c9f42d51b0b4130ced53b85482cb6ab54cd30c21", 898_158, 582066369),
        ("65378dae648a7a4f1a7ef0ce02c395cba04cb9146f41be08420d40cc23f8173d", 68_697, 582065246),
    ),
    2002: (
        ("95704f27055d2ccab49e15621c4fb20ba7e1a1fa00cc0278dd6341736beadaaa", 887_802, 582066423),
        ("8da5fd8bf5a78255e7c0d049314eb33fa1e6bb36d35457de7e1fac8ada7d1544", 87_017, 582065274),
    ),
    2003: (
        ("dda015c7b02d7fd420baa739c57ad5f7c63c6822cefeaae0d4ab98bdc1014862", 968_383, 603727863),
        ("2039aa3e8df08df91b9624f11089623997007021eb7e9264b9e59bfbdfa1edaf", 79_278, 582065296),
    ),
    2004: (
        ("a46efac6d99d71a684f5460015ac634db4b55843956276f3295d82c0e7fbdf14", 1_095_351, 603727927),
        ("1a480a7bddc54648cdc9447511973a9aeb6a9d89d169d054353b4e7850b76f80", 86_195, 582065324),
    ),
    2005: (
        ("13be19bede7071b5fabcb87c9ba343a88fe333dce7486d8ec3916e09246ddc73", 1_087_433, 582066539),
        ("4f278f172cc1c403987e95432777452e1b3e78f702e7c7ba6a77e9a81e4552ee", 86_040, 582065357),
    ),
    2006: (
        ("f293b9f24eef1900c3f8c9cb8ce4a1854496a4c67c63c67e11956245023fe5f7", 1_133_726, 582066585),
        ("a1837cce5227c5d740166783a92655dc5d64d05126a3d5ad267bc61090428027", 79_147, 582065381),
    ),
    2007: (
        ("f00a804dfb172e0913c693ea62484e76a7729209395248966d6216a68da62aff", 1_050_917, 582066621),
        ("dd2bdf37e35da874a572fbb0d73409e0d837e9ab7880bbaab3d0ea2de7c6a9f6", 79_715, 582065424),
    ),
    2008: (
        ("3e42ba40b1fc12a2f58b15038e3046df6f190edb499023727cad0fda3e678c65", 1_007_643, 582066645),
        ("2f1c2e4f1b2e8f275b0b866dd226b8087797feb430f9dc918133e2e3ed966cea", 80_045, 582065466),
    ),
    2009: (
        ("e5957603f437458c347626bbb10cf71a494dc12d7f864522fa3245e38653476c", 1_032_736, 582066698),
        ("b99ccbc2f7cea9d51d24dd4677c6f2f309ce7f56be66af9538a08830fa281876", 78_314, 582065520),
    ),
    2010: (
        ("fa8ca61be522d874dd605e65a92805ad7ad3055c210b9d56487827b861a1ef79", 1_091_849, 582066733),
        ("560bd168c66b30d53fe883b09b07bf4a20b48ff52c9bafb54403164d9cabceb4", 78_653, 582065564),
    ),
    2011: (
        ("231e3baa7446833f00cb3131793e980be9bafffd0e98527342b8675a56df5e57", 845_606, 582066759),
        ("fa1a2f2aa5fcc1efee3f7e610feb384bb260cee13b2e1f5cc50decc710a963da", 83_328, 582065604),
    ),
    2012: (
        ("28370a2cb0ad4d0cfc9da153fc1203ca6f9bc0bc1985139cf815072756f21e74", 1_097_451, 582066790),
        ("e6e34bb1837ad17504518be7b53f8363c5104bd21a27f9c6131e47d1508ba9ae", 88_455, 582065628),
    ),
    2013: (
        ("ae9ceeb16edae501975bacb9a203df2030b5fdc390d164b5b17c6825a7043800", 1_148_288, 582066845),
        ("10d72a3ad60adf3f3da08cb97447af3864b702f79cf8458e27b733ae7102cbe3", 89_813, 582065655),
    ),
    2014: (
        ("7294a7660e5c317956ef8304770553971b0d4759c7ef7d6bb73c871645d428a4", 1_258_026, 603727989),
        ("9a9a1acce5f63eeec2f8ef58b2121f7e4e37bd74651acb60eb9ebf76e9714295", 85_984, 582065693),
    ),
    2015: (
        ("28ec706dfbd745a3dd6f902c7f37adb3361a71a1ea83e628c21a3fd44ba36d19", 1_196_376, 582066911),
        ("dde5ade6aeb776832bdb835ddecf29137d268784e17e1ba93df2e729a908c25a", 91_987, 582065720),
    ),
    2016: (
        ("616df99ca344f68d08f134d5449a8cdf130e38ec88c16c3201b9face2d82f70b", 1_283_777, 582066943),
        ("35bdf39947528451aacab2cfe5150c5c95da94f1f36b8fdedf7cfd713a975fac", 90_701, 582065772),
    ),
    2017: (
        ("9e86aca93b3af2345049b5c1df76ddc60c635c30410388e067f5b067ffce9419", 1_298_311, 582066969),
        ("9bd46cc3c3c0c12111c6ab264bea931e280008f159354d0484936656f7523518", 91_657, 582065797),
    ),
    2018: (
        ("f739e1beba3fe933b73df74ccbe8a5170b0a927b24a4dff8822b81e5d6a5823d", 1_365_413, 603728050),
        ("466d05efda5536967da731ba56738f4bb6aead16dad23c9df7de94ee384079b8", 92_601, 582065824),
    ),
    2019: (
        ("38261e88040d3a8c59a2a26f6266a308b3d7dad5a65f1a7391c2d0bff10960f4", 1_211_140, 582067054),
        ("4e02b058da12f769376924665746d00be73b4c8329d11a11098cb3ed76ad9348", 94_640, 582065880),
    ),
    2020: (
        ("5c2a8a42a701b796d0b4be36e7ba33bdeb1f8a1044246cf3895f43142347471f", 1_204_965, 582067089),
        ("6200ee8c101b7744b69095c571ecfe2f07975ac7344ab315fa13838c045c327a", 92_018, 582065940),
    ),
    2021: (
        ("48d4919b1e9ed5c7de302251a64a9d5f4c79e7f2f81b4f78b24bedaaaf75ddd9", 1_478_458, 582067121),
        ("82def41b5cb5e29b279b2e9f56a8482fd6b20ddffec1b3b6c36995e2e6c9407d", 96_301, 582066006),
    ),
    2022: (
        ("e99075847d7748db1ea414b888fc00cfb9ee7bb9727e58794ef2e7fccbe2efb7", 1_469_829, 582067188),
        ("441759669ae9f7afbf39f4e40dc82dc4fe2378148d3e7036ad3f10b89d390260", 88_694, 582066033),
    ),
    2023: (
        ("325b2d18cdf09a0ba73bf51d32b62797bdb996bf82637c768b644d91d59c6420", 1_409_831, 582067239),
        ("60223eff0c8e587efcdd7b8951f641c86965360627254feaccf04d745210a5ec", 89_353, 582066062),
    ),
    2024: (
        ("3d4d1eaa57bb4585b7a9aaba2e77e0ad665d13d9e0b4b97d0859864f2d2b19b5", 1_497_184, 582067329),
        ("6e090b868c8bd049e52631b08facd1fc46dcefb98a8dc2c779c68926d7dfcb60", 94_824, 582066103),
    ),
}

SEASONS = tuple(sorted(_ARCHIVE_PINS))

# Conditional-research seasons (ADR-0044). There is no V2 (nbastats), data.nba or pbpstats feed
# for 2025–26, and no Bentes lineup evidence is pinned. These are not part of ``SEASONS``.
_CONDITIONAL_ARCHIVE_PINS: dict[int, dict[str, tuple[str, int]]] = {
    2025: {
        "nbastatsv3": (
            "790a01ea3f0b2f8335d96bd687e21501551fc8cdea3ada83457ee3208a940671",
            8_967_164,
        ),
        "nbastatsv3_po": (
            "22f8479396ee7c5cd5a286f884eab4f9020d145e49cdfd7499d8abad5e70852c",
            614_224,
        ),
        "cdnnba": ("a5d1bed30778430816b755676649cb2e3690ea62df5d96f4d9d6e9a8b8839339", 19_290_552),
        "cdnnba_po": ("3a633c7f53f7012b49836e0687a29eaabaca570bafef45b08bab94a6e0828f0a", 919_392),
        "shotdetail": (
            "dcb6c29edda8463132ab62f63118b5cee80d751bcbee9ad98fa38ebe12e6d33c",
            2_825_192,
        ),
        "shotdetail_po": (
            "3c7cf568af492ff3fa7c348d8de82ac8cff74bd37f1040c0daedc073ed5ede34",
            191_764,
        ),
    },
}
# A conditional season archived at a later provider revision than ``ARCHIVE_REVISION`` names it
# here, so that every earlier snapshot keeps its recorded revision (revision 4, #191).
_CONDITIONAL_REVISIONS: dict[int, str] = {}
_CONDITIONAL_BOX_PINS: dict[int, tuple[tuple[str, int], tuple[str, int]]] = {
    2025: (
        ("78cb539ad03d9facac58837f0d1938e734fcd62b35d6e5f86206a570c645b2e3", 161_353),
        ("df9cd24ad752c306a08ef2dbd7bd9160335db507b96efa9ce1650d951392f801", 1_673_418),
    ),
}


def is_conditional(start_year: int, conditional: bool = False) -> bool:
    """Whether this season is built under the ADR-0044 opt-in."""
    return conditional and start_year in CONDITIONAL_YEARS


def pinned_season(start_year: int, *, conditional: bool = False) -> int:
    """Return a season with pinned sources, refusing the confirmatory holdout and later.

    ``conditional=True`` additionally admits the ADR-0044 conditional-research seasons.
    """
    if is_conditional(start_year, conditional):
        return start_year
    if start_year >= HOLDOUT_START_YEAR:
        raise ValueError(
            f"Season {start_year} is reserved for the confirmatory holdout (issue #42) "
            "and cannot be captured, loaded or built here"
        )
    if start_year not in _ARCHIVE_PINS:
        raise ValueError(f"No pinned sources for the season starting in {start_year}")
    return start_year


def _archive(name: str, sha256: str, size_bytes: int, revision: str = ARCHIVE_REVISION) -> Source:
    base = f"https://raw.githubusercontent.com/shufinskiy/nba_data/{revision}/datasets"
    return Source(name, f"{base}/{name}", sha256, size_bytes, "shufinskiy", revision)


def _pins(start_year: int, conditional: bool) -> dict[str, tuple[str, int]]:
    year = pinned_season(start_year, conditional=conditional)
    return (
        _CONDITIONAL_ARCHIVE_PINS[year]
        if is_conditional(year, conditional)
        else _ARCHIVE_PINS[year]
    )


def has_livedata(start_year: int, *, conditional: bool = False) -> bool:
    """Whether the pinned archive holds NBA liveData (``cdnnba``) for this season.

    The #51 register records liveData as absent from the provider inventory before 2020–21,
    and data.nba before 2016–17. Builds for those seasons run without the feed, and every
    other feed is required.
    """
    return LIVEDATA in _pins(start_year, conditional)


def has_pbpstats(start_year: int, *, conditional: bool = False) -> bool:
    """Whether the pinned archive holds pbpstats.com evidence for this season (from 2000-01, #491)."""
    return "pbpstats" in _pins(start_year, conditional)


def has_datanba(start_year: int, *, conditional: bool = False) -> bool:
    """Whether the pinned archive holds data.nba.com events for this season (from 2016–17)."""
    return DATANBA in _pins(start_year, conditional)


def datanba_has_order(start_year: int, *, conditional: bool = False) -> bool:
    """Whether the season's data.nba archive carries the ``ord`` field (from 2017–18)."""
    return (
        has_datanba(start_year, conditional=conditional) and start_year >= FIRST_DATANBA_ORDER_YEAR
    )


def _archives(start_year: int, feeds: tuple[str, ...], conditional: bool = False) -> list[Source]:
    pins = _pins(start_year, conditional)
    cond = is_conditional(start_year, conditional)
    revision = (
        _CONDITIONAL_REVISIONS.get(start_year, ARCHIVE_REVISION) if cond else ARCHIVE_REVISION
    )
    return [
        _archive(f"{stem}_{start_year}.tar.xz", *pins[stem], revision)
        for feed in feeds
        if feed in pins
        and (feed != LIVEDATA or has_livedata(start_year, conditional=conditional))
        and (feed != DATANBA or has_datanba(start_year, conditional=conditional))
        for stem in (feed, f"{feed}_po")
    ]


def lineup_stat_names(start_year: int, *, conditional: bool = False) -> tuple[str, str]:
    """Bentes regular-season and playoff lineup files, which are named by ending year."""
    end = pinned_season(start_year, conditional=conditional) + 1
    return f"lineup_stats_regular_{end}.parquet", f"lineup_stats_playoffs_{end}.parquet"


def season_sources(start_year: int, *, conditional: bool = False) -> tuple[Source, ...]:
    """Pinned build inputs for one season. Box logs keep season-neutral snapshot names.

    A conditional season (ADR-0044) has no V2 (``nbastats``) or ``datanba`` feed.
    """
    year = pinned_season(start_year, conditional=conditional)
    team, player = (
        _CONDITIONAL_BOX_PINS[year] if is_conditional(year, conditional) else _BOX_PINS[year]
    )
    end = start_year + 1
    return (
        *_archives(
            start_year,
            ("nbastats", "nbastatsv3", "shotdetail", "cdnnba", "datanba"),
            conditional,
        ),
        *(
            Source(
                f"{kind}_game_logs.parquet",
                f"{BOX_BASE}/{kind}_game_logs/season={end}/data.parquet",
                sha256,
                size_bytes,
                "billmill",
                local_name=f"{kind}_game_logs_{end}.parquet",
            )
            for kind, (sha256, size_bytes) in (("team", team), ("player", player))
        ),
    )


def season_evidence_sources(start_year: int, *, conditional: bool = False) -> tuple[Source, ...]:
    """Pinned comparison feeds for one season. These files are never inputs to a build.

    A conditional season (ADR-0044) pins only its liveData archive as evidence.
    """
    if is_conditional(start_year, conditional):
        return tuple(_archives(start_year, ("cdnnba",), conditional))
    names = lineup_stat_names(start_year)
    return (
        *_archives(start_year, ("datanba", "cdnnba", "pbpstats")),
        *(
            Source(
                name,
                f"{BENTES_BASE}/lineup_stats/{name}",
                sha256,
                size_bytes,
                "bentes",
                f"github-release-asset-{asset}",
            )
            for name, (sha256, size_bytes, asset) in zip(
                names, _BENTES_PINS[start_year], strict=True
            )
        ),
    )


SOURCES = season_sources(2022)
# Independent comparison evidence. These files are never inputs to a pilot build.
EVIDENCE_SOURCES = season_evidence_sources(2022)


class Artifact(TypedDict):
    artifact_id: str
    name: str
    uri: str
    source_id: str
    upstream_namespace: str
    source_revision: str | None
    sha256: str
    size_bytes: int
    retrieved_at: str
    rights_ref: str


class Snapshot(TypedDict):
    schema_version: int
    season_start_year: int
    attribution: str
    terms: str
    artifacts: list[Artifact]
    # Set when the bytes were copied from a local audit capture instead of downloaded.
    # Each artifact's retrieved_at is then the modification time of the captured file.
    local_capture: NotRequired[str]
    # Present only for a conditional-research season (ADR-0044).
    conditional_research: NotRequired[str]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def sha256_file(path: Path) -> str:
    with path.open("rb") as data:
        return file_digest(data, "sha256").hexdigest()


def verify_artifact(path: Path, source: Source) -> None:
    if path.stat().st_size != source.size_bytes or sha256_file(path) != source.sha256:
        raise ValueError(f"Source bytes differ from the audited snapshot for {source.name}")


def _download(path: Path, source: Source) -> str:
    with urlopen(source.uri, timeout=45) as response:
        with path.open("xb") as target:
            for block in iter(lambda: response.read(65536), b""):
                if target.tell() + len(block) > source.size_bytes:
                    raise ValueError(f"Source exceeds audited size for {source.name}")
                target.write(block)
    return utc_now()


def _copy_local(path: Path, source: Source, local: Path) -> str:
    original = local / (source.local_name or source.name)
    if not original.is_file():
        raise FileNotFoundError(f"Local capture lacks {original.name}")
    verify_artifact(original, source)
    with original.open("rb") as data, path.open("xb") as target:
        shutil.copyfileobj(data, target)
    modified = datetime.fromtimestamp(original.stat().st_mtime, timezone.utc)
    return modified.isoformat()


def capture_snapshot(
    directory: Path,
    sources: tuple[Source, ...] | None = None,
    season_start_year: int = 2022,
    local: Path | None = None,
    *,
    conditional: bool = False,
) -> Snapshot:
    """Store one complete acquisition in a new, private directory.

    With ``local``, copy already captured bytes from that directory instead of downloading.
    Every file must match its pinned size and SHA-256 either way.
    """
    pinned_season(season_start_year, conditional=conditional)
    sources = (
        season_sources(season_start_year, conditional=conditional) if sources is None else sources
    )
    directory.mkdir(mode=0o700, parents=True)
    snapshot: Snapshot = {
        "schema_version": 1,
        "season_start_year": season_start_year,
        "attribution": ATTRIBUTION,
        "terms": NBA_TERMS,
        "artifacts": [],
    }
    if is_conditional(season_start_year, conditional):
        snapshot["conditional_research"] = CONDITIONAL_MARKER
    if local is not None:
        snapshot["local_capture"] = "/".join(local.resolve().parts[-2:])
    try:
        for source in sources:
            path = directory / source.name
            if local is None:
                retrieved_at = _download(path, source)
            else:
                retrieved_at = _copy_local(path, source, local)
            verify_artifact(path, source)
            snapshot["artifacts"].append(
                Artifact(
                    artifact_id=f"{source.name}@{source.sha256}",
                    name=source.name,
                    uri=source.uri,
                    source_id=source.publisher,
                    upstream_namespace="nba",
                    source_revision=source.revision,
                    sha256=source.sha256,
                    size_bytes=source.size_bytes,
                    retrieved_at=retrieved_at,
                    rights_ref=RIGHTS_REF,
                )
            )
        write_json(directory / "snapshot.json", snapshot)
    except BaseException:
        shutil.rmtree(directory)
        raise
    return snapshot


def load_snapshot(
    directory: Path,
    sources: tuple[Source, ...] | None = None,
    season_start_year: int | None = None,
    *,
    conditional: bool = False,
) -> Snapshot:
    snapshot = cast(Snapshot, json.loads((directory / "snapshot.json").read_text(encoding="utf-8")))
    year = snapshot["season_start_year"]
    if (
        snapshot["schema_version"] != 1
        or type(year) is not int
        or (season_start_year is not None and year != season_start_year)
        or snapshot["attribution"] != ATTRIBUTION
        or snapshot["terms"] != NBA_TERMS
    ):
        raise ValueError("Invalid source snapshot")
    pinned_season(year, conditional=conditional)
    if snapshot.get("conditional_research") != (
        CONDITIONAL_MARKER if is_conditional(year, conditional) else None
    ):
        raise ValueError("Snapshot conditional-research marker does not match the season")
    sources = season_sources(year, conditional=conditional) if sources is None else sources
    records = {row["name"]: row for row in snapshot["artifacts"]}
    if len(records) != len(snapshot["artifacts"]) or records.keys() != {s.name for s in sources}:
        raise ValueError("Snapshot must contain each pinned artifact exactly once")
    for source in sources:
        record = records[source.name]
        if (
            record["uri"] != source.uri
            or record["sha256"] != source.sha256
            or record["size_bytes"] != source.size_bytes
            or record["artifact_id"] != f"{source.name}@{source.sha256}"
            or record["source_id"] != source.publisher
            or record["upstream_namespace"] != "nba"
            or record["source_revision"] != source.revision
            or record["rights_ref"] != RIGHTS_REF
        ):
            raise ValueError(f"Source manifest differs from the pinned record for {source.name}")
        captured = datetime.fromisoformat(record["retrieved_at"])
        if captured.tzinfo is None or captured.utcoffset() != timezone.utc.utcoffset(captured):
            raise ValueError(f"Source capture timestamp must be UTC for {source.name}")
        verify_artifact(directory / source.name, source)
    return snapshot
