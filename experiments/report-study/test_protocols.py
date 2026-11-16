import copy
import json
from pathlib import Path
import tempfile
import unittest
from compare_runs import join
from lossless import pack,unpack
from pack_edition import build

class Protocols(unittest.TestCase):
    def test_single_report_pack_does_not_require_comparison_or_study(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);source=root/'source';source.mkdir()
            text='<html><script>\nconst reportData = {"samples":[{"x":-0.0,"y":1e-20}]};\n</script></html>'
            (source/'flight-0.html').write_text(text)
            for name in ['flight-0-evidence.json','flight-0-proof.json','navigation.json','report-input.json']:
                (source/name).write_text('{}')
            (source/'flight-0.svg').write_text('<svg/>')
            (source/'report.html').write_text('<html>Single report</html>')
            target=root/'packed';build(source,target)
            self.assertTrue(json.loads((target/'packing-receipt.json').read_text())['roundtrip_html_exact'])
            self.assertFalse((target/'data/study.json.gz').exists())
            self.assertFalse((target/'data/compare.html.gz').exists())
            (source/'navigation.json').unlink()
            with self.assertRaises(FileNotFoundError):
                build(source,root/'incomplete')
    def test_numeric_literals_roundtrip(self):
        raw='{"samples":[{"x":-0.0,"y":1e-20,"s":"quoted \\\" }"},{"x":0.0,"y":2.35,"s":"plain"}]}';pool={};self.assertEqual(unpack(pack(raw,pool),pool),raw)
    def test_join_accounts_for_changes_and_unmatched_without_name_matching(self):
        o={'mission':'m','cohort':'c','physical_sha256':'physical-a','occurrence':0,'variant':'a','outcome':'landed','verified_landing':True,'values':{'fuel':10},'capture_sha256':'source-a'}
        a={'metrics':[{'id':'fuel'}],'observations':[o]};b=copy.deepcopy(a);b['observations'][0].update(mission='renamed',values={'fuel':9},capture_sha256='source-b');b['observations'].append({**o,'physical_sha256':'physical-b'})
        r=join(a,b,'a','a','contract','contract');self.assertEqual((r['matched'],r['scientific_changes'],r['candidate_only']),(1,1,1));self.assertEqual(r['same_captures'],0)
        with self.assertRaises(ValueError):join(a,b,'a','a','old','new')
        b['observations'].append(b['observations'][0])
        with self.assertRaises(ValueError):join(a,b,'a','a','contract','contract')

if __name__=='__main__':unittest.main()
