import xml.etree.ElementTree as ET

import pytest
from lantern import xmlstore



def test_a_name_xml_cannot_hold_never_breaks_the_file():
    data = xmlstore.merge_sources(None, [("music", "mus\x01ic\ufffe", "http://nas/music%01/")])
    assert [n.text for n in ET.fromstring(data).iter("name")] == ["music"]
    with pytest.raises(ValueError):
        xmlstore.merge_sources(None, [("video", "Films", "smb://nas/a\x02/")])
