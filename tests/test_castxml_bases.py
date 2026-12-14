"""castxml_bases lit un attribut prive du scanner de pygccxml : s'il disparait, echec franc."""

import pytest

from scry.parsing import castxml_bases


def test_attribut_prive_trouve():
    class Scanner(object):
        pass
    s = Scanner()
    s._scanner_t__declarations = {"_1": "decl"}
    assert castxml_bases.declarations_of(s) == {"_1": "decl"}


def test_autre_pygccxml_echec_franc():
    """En silence, toutes les classes de base perdraient leur offset."""
    with pytest.raises(castxml_bases.PygccxmlIncompatible, match="pygccxml<4"):
        castxml_bases.declarations_of(object())
