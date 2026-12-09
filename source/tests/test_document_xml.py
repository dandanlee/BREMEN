import unittest
from office import document_xml, artifact_checks


class DocumentXML(unittest.TestCase):
    def test_declarations_are_rejected_before_expansion_in_both_encodings(self):
        for xml in ('<!DOCTYPE a [<!ENTITY x "sample">]><a>&x;</a>',
                    '<!DOCTYPE a SYSTEM "urn:blocked"><a/>'):
            for encoding in ('utf-8','utf-16'):
                for parse in (document_xml.tree,document_xml.dom):
                    with self.subTest(parse=parse.__name__,encoding=encoding):
                        with self.assertRaisesRegex(ValueError,'XML'):
                            parse(xml.encode(encoding))

    def test_normal_namespaces_and_predefined_entities_survive(self):
        xml='<w:p xmlns:w="urn:test">A &amp; B</w:p>'.encode('utf-16')
        self.assertEqual(document_xml.tree(xml).text,'A & B')
        self.assertIn('<w:p xmlns:w="urn:test">A &amp; B</w:p>',document_xml.dom(xml).toxml())

    def test_svg_uses_the_same_guard(self):
        with self.assertRaisesRegex(ValueError,'XML'):
            artifact_checks.vector('<!DOCTYPE svg><svg xmlns="http://www.w3.org/2000/svg"/>')
