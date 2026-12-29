"""Check both co-op launch paths using the installed MO campaign catalogue."""
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import unittest
import launch


class CoopBaseTests(unittest.TestCase):
    def test_only_the_seven_native_mcv_openings_change(self):
        catalogue = launch.BRIDGE / 'Client/INI/MentalOmegaMaps.ini'
        entries = re.findall(r'(?mi)^\[(MapsMO\\Cooperative\\coop_\w+)\]',
                             catalogue.read_text(encoding='utf-8-sig'))
        self.assertEqual(len(entries), 36)
        expected = {'ala', 'sneedle', 'slights', 'sthunder', 'srepen', 'emind', 'enecro'}
        room = ('[Settings]\nBases=No\nUnitCount=0\nCredits=10000\n'
                '[SpawnLocations]\nMulti1=1\nMulti2=0\n')
        with TemporaryDirectory() as temp:
            lobby, wd = Path(temp)/'room', Path(temp)/'match'
            lobby.mkdir()
            wd.mkdir()
            (lobby/'spawn.ini').write_text(room, encoding='utf8')
            for mission in entries:
                with self.subTest(mission=mission):
                    name = launch.section(catalogue, mission)['Description']
                    (lobby/'map-name.txt').write_text(name, encoding='utf8')
                    (lobby/'coop.txt').write_text(mission+'\nCo-Op Normal', encoding='utf8')
                    data = (launch.BRIDGE/'Client'/(mission+'.map')).read_bytes()
                    (lobby/'spawnmap.ini').write_bytes(data)
                    launch.prepare('coop', wd, 2, lobby)
                    actual = (wd/'spawn.ini').read_text(encoding='utf8').split('\n[HouseBots]')[0]
                    requires_mcv = mission.lower().split('coop_')[-1] in expected
                    self.assertEqual(actual, room.replace('Bases=No', 'Bases=Yes') if requires_mcv else room)
                    self.assertEqual((wd/'spawnmap.ini').read_bytes(),
                                     launch.coop_transfers(data, mission))

    def test_low_rider_preset_and_regular_team(self):
        with TemporaryDirectory() as temp:
            coop, _ = launch.preset('coop', Path(temp), 2)
            self.assertIn('\nBases=Yes\n', coop)
            self.assertIn('\nUnitCount=0\n', coop)
            team, _ = launch.preset('team', Path(temp), 2)
            self.assertIn('\nBases=yes\n', team)
            self.assertIn('\nUnitCount=5\n', team)

    def test_insert_only_in_settings(self):
        text = '[Settings]\nSide=6\n[Other]\nBases=No\n'
        mission = r'MapsMO\Cooperative\coop_enecro'
        result = launch.coop_start_options(text, mission.upper())
        self.assertEqual(result, '[Settings]\nBases=Yes\nSide=6\n[Other]\nBases=No\n')
        self.assertEqual(launch.coop_start_options(result, mission), result)
        self.assertEqual(launch.coop_start_options(text, mission + '_custom'), text)


if __name__ == '__main__':
    unittest.main()
