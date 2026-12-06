import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / 'kvstore.py'


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def run_cli(self, commands):
        return subprocess.run([sys.executable, str(SCRIPT)], input=commands,
                              text=True, capture_output=True, check=True,
                              cwd=self.temp.name).stdout.splitlines()

    def test_basic(self):
        self.assertEqual(self.run_cli('SET a 1\nSET a 2\nGET a\nGET missing\nEXIT\n'),
                         ['OK', 'OK', '2', '(nil)'])
        self.assertTrue((pathlib.Path(self.temp.name) / 'data.db').exists())
        self.assertEqual(self.run_cli('GET a\nEXISTS a\nDEL a\nEXISTS a\n'),
                         ['2', '1', '1', '0'])

    def test_multi_range(self):
        self.assertEqual(self.run_cli('MSET c 3 a 1 b 2\nMGET a c x\nRANGE a b\n'),
                         ['OK', '1 3 (nil)', 'a b'])

    def test_ttl(self):
        self.assertEqual(self.run_cli('SET a 1\nTTL a\nEXPIRE a 0\nTTL a\nGET a\n'),
                         ['OK', '-1', '1', '-2', '(nil)'])

    def test_transactions(self):
        self.assertEqual(self.run_cli('BEGIN\nSET a 1\nABORT\nGET a\nBEGIN\nSET b 2\nCOMMIT\n'),
                         ['OK', 'OK', 'OK', '(nil)', 'OK', 'OK', 'OK'])
        self.assertEqual(self.run_cli('GET b\nBEGIN\nSET b 4\nEXIT\n'), ['2', 'OK', 'OK'])
        self.assertEqual(self.run_cli('GET b\n'), ['2'])

    def test_hash_list_counter_flush(self):
        self.assertEqual(self.run_cli('HSET h f x\nHSET h f y\nHGET h f\nHGETALL h\n'
                                      'LPUSH l a\nRPUSH l b\nLRANGE l 0 -1\nINCR n\nDECR n\n'),
                         ['1', '0', 'y', 'f y', '1', '2', 'a b', '1', '0'])
        self.assertEqual(self.run_cli('HGET h f\nLRANGE l 0 -1\nGET n\nFLUSHDB\nEXISTS h\n'),
                         ['y', 'a b', '0', 'OK', '0'])
        self.assertEqual(self.run_cli('GET n\n'), ['(nil)'])

    def test_torn_record(self):
        self.run_cli('SET a good\n')
        with open(pathlib.Path(self.temp.name) / 'data.db', 'ab') as stream:
            stream.write(b'[["put",')
        self.assertEqual(self.run_cli('GET a\nSET b next\n'), ['good', 'OK'])
        self.assertEqual(self.run_cli('GET b\n'), ['next'])


if __name__ == '__main__':
    unittest.main()
