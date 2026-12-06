import unittest
from datetime import datetime, timedelta
from core.utils.game_scraper import parse_completed_schedule, BJT


class CompletedScheduleTests(unittest.TestCase):
    def test_real_finished_row_preserves_names_scores_and_observation_basis(self):
        html='''<li data-time="2026-12-06 01:30" id="saishi2348678"><time>01:30</time>
        <span class="_league">2026英雄联盟红牛杯</span><span class="_teams">
        T1 <img src="https://duihui.duoduocdn.com/a.png"><span>1 - 0</span>
        <img src="https://duihui.duoduocdn.com/b.png">G2</span></li>'''
        now=datetime(2026,12,6,10,0,tzinfo=BJT)
        row=parse_completed_schedule(html,['英雄联盟'],now)[0]
        self.assertEqual((row['team_a'],row['team_b']),('T1','G2'))
        self.assertEqual((row['score_a'],row['score_b']),(1,0))
        self.assertEqual(row['type'],'LOL')
        self.assertEqual(row['status'],'finished')
        self.assertEqual(row['finishedAtSource'],'observed')
        self.assertEqual(row['finishedAt'],now.isoformat())
        self.assertEqual(parse_completed_schedule(html,['英雄联盟'],now+timedelta(days=2)),[])
        self.assertEqual(parse_completed_schedule(html,['篮球'],now),[])

    def test_unconfirmed_results_and_zero_score_lol_do_not_become_completed(self):
        for score in [' - ','0 - 0','直播中']:
            html=f'''<li data-time="2026-12-06 01:30" id="saishi1">
            <span class="_league">英雄联盟</span><span class="_teams">T1<span>{score}</span>G2</span></li>'''
            self.assertEqual(parse_completed_schedule(html,now=datetime(2026,12,6,10,tzinfo=BJT)),[])


if __name__=='__main__': unittest.main()
