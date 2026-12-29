"""Offline launcher tests, no game or HTTP calls."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
import sys
from unittest.mock import patch

import launch
import settings_mo


class MoneyTests(unittest.TestCase):
    def test_launch_selection_reaches_game(self):
        class Intercept(Exception):
            pass
        for mode,lobby,value in [('team',True,1),('team',True,5),('coop',True,10),('coop',False,3)]:
            argv=['launch.py',mode]+(['--lobby','fixture'] if lobby else [])+['--client','--money-factor',str(value)]
            with (TemporaryDirectory() as temp,patch.object(sys,'argv',argv),
                  patch.object(launch,'ROOT',Path(temp)/'AI'),patch.object(launch,'BRIDGE',Path(temp)),
                  patch('commander.key',return_value=''),patch('launch.socket.create_connection'),
                  patch('launch.prepare'),patch('prepare.sync_profile'),patch('launch.shutil.copytree'),
                  patch('launch.subprocess.Popen',side_effect=Intercept) as game,patch('builtins.print')):
                ini=Path(temp)/'Launcher.ini'
                ini.write_text('[LocalAI]\nMoneyMultiplier=1\n',encoding='utf8')
                with self.assertRaises(Intercept):
                    launch.main()
                self.assertIn('MoneyMultiplier='+str(value)+'\n',ini.read_text(encoding='utf8'))
                self.assertEqual(game.call_args.args[0][0],launch.engine_path(mode,value))
                self.assertEqual(game.call_args.kwargs['env']['VERA_MO_MONEY_FACTOR'],str(value))
                self.assertEqual((game.call_args.kwargs['cwd']/'money-factor.txt').read_text(),str(value))

    def test_all_steps(self):
        for case in ('coop','team'):
            for n in range(1,11):
                args=SimpleNamespace(case=case,hidden=False,frames=0,money_factor=n)
                env=launch.game_environment(args,Path.cwd())
                self.assertEqual(env['VERA_MO_MONEY_FACTOR'],str(n))
                self.assertEqual(env['VERA_MO_ALLY'],'1')
                self.assertEqual(launch.engine_path(case,n).name,
                    'vera20k-bot-layout.exe')

    def test_normal_modes_clean_environment(self):
        with patch.dict(os.environ,VERA_MO_ALLY='1',VERA_MO_MONEY_FACTOR='10'):
            for case in ('battle','dawn'):
                env=launch.game_environment(SimpleNamespace(case=case,hidden=False,frames=0),Path.cwd())
                self.assertNotIn('VERA_MO_MONEY_FACTOR',env)
                self.assertNotIn('VERA_MO_ALLY',env)
                self.assertEqual(launch.engine_path(case,10).name,'vera20k-bot-rules.exe')

    def test_persist_without_reformat(self):
        with TemporaryDirectory() as temp:
            path=Path(temp)/'Launcher.ini'
            for eol in ('\r\n','\n'):
                original=eol.join(['\ufeff[LocalAI]','; 模型','moneyMultiplier = 1',
                                   'APIKeyFile=example.txt','[Other]','MoneyMultiplier=9',''])
                path.write_bytes(original.encode())
                launch.remember_money(path,10)
                self.assertEqual(path.read_bytes(),original.replace(' = 1',' = 10').encode())
                launch.remember_money(path,1)
                self.assertEqual(path.read_bytes(),original.encode())
                path.write_bytes(b'[LocalAI]\nModel=test\n')
                launch.remember_money(path,7)
                self.assertEqual(path.read_bytes(),b'[LocalAI]\nMoneyMultiplier=7\nModel=test\n')
                for n in (0,11,1.5,True):
                    with self.assertRaises(ValueError):
                        launch.remember_money(path,n)

    def test_default_and_bounds(self):
        with TemporaryDirectory() as temp:
            path=Path(temp)/'Launcher.ini'
            # Keep the user's real endpoint, key path and installation paths out of the fixture.
            cfg=settings_mo.ConfigParser(interpolation=None)
            cfg.read(settings_mo.INI,encoding='utf-8-sig')
            cfg['LocalAI'].update(BaseURL='http://127.0.0.1:5000/v1',APIKeyFile='',Model='mock')
            cfg['MentalOmega']['SourceDir']=''
            cfg.remove_option('LocalAI','MoneyMultiplier')
            with path.open('w',encoding='utf8') as f:
                cfg.write(f)
            self.assertEqual(settings_mo.read(path)['money_factor'],1)
            launch.remember_money(path,10)
            self.assertEqual(settings_mo.read(path)['money_factor'],10)
            for val in ('0','11','1.5','invalid'):
                cfg['LocalAI']['MoneyMultiplier']=val
                with path.open('w',encoding='utf8') as f:
                    cfg.write(f)
                with self.assertRaises(ValueError):
                    settings_mo.read(path)


if __name__=='__main__':
    unittest.main()
