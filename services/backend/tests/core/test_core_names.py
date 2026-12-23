import pytest

from runback.core.names import name_key, natural_sort_key


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Genshin", "genshin"),
        ("Beat Saber", "BeatSaber"),
        ("beat_saber", "Beat-Saber"),
        ("Pokémon White", "Pokemon White"),
        ("Hi-Fi Rush", "HiFi Rush"),
        ("Vice_Session_4", "Vice - Session 04"),
        ("Ｇｅｎｓｈｉｎ", "Genshin"),
    ],
)
def test_spelling_variants_share_a_key(first, second):
    assert name_key(first) == name_key(second)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("MarioKart", "MarioKartWorld"),
        ("GuiltyGear", "GuiltyGearStrive"),
        ("zelda_breathofthewild", "zelda_tearsofthekingdom"),
        ("Persona5Royal", "Persona5Strikers"),
        ("Session 1 2", "Session 12"),
        ("Session 1", "Session 10"),
        ("!!!", "???"),
        ("かき", "がき"),
    ],
)
def test_different_names_keep_different_keys(first, second):
    assert name_key(first) != name_key(second)


def test_numbers_sort_by_value():
    names = ["Session 100.mp4", "Session 10.mp4", "Session 09.mp4", "session 2.mp4"]

    assert sorted(names, key=natural_sort_key) == names[::-1]


def test_names_that_are_not_utf8_give_storable_keys():
    name = b"Run \xff 2".decode("utf-8", "surrogateescape")

    assert name_key(name).encode("utf-8")
    assert natural_sort_key(name).encode("utf-8")
