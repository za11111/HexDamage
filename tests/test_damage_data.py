import unittest
from unittest.mock import patch

from damage_data import (
    LcuClient,
    _client_from_command_line,
    apply_multiplier,
    balanced_groups,
    group_bonuses,
    match_team,
    parse_damage,
    parse_multiplier,
    parse_paste,
    ordered_groups,
    local_post,
)
from multiplier_settings import lookup_multiplier


class DamageDataTests(unittest.TestCase):
    def test_per_player_multiplier(self):
        self.assertEqual(apply_multiplier(18560, parse_multiplier("1.2")), 22272)
        self.assertEqual(apply_multiplier(18560, parse_multiplier("120%")), 22272)
        self.assertEqual(apply_multiplier(18560, parse_multiplier("0.5x")), 9280)
        self.assertEqual(parse_multiplier(""), parse_multiplier("1.00"))
        self.assertEqual(apply_multiplier(None, parse_multiplier("1.25")), None)
        for value in ("-1", "nan", "inf", "100.1", "10001%"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_multiplier(value)

    def test_wegame_process_arguments_create_a_client(self):
        client = _client_from_command_line(
            '"C:/LeagueClientUx.exe" --app-port=12345 "--remoting-auth-token=sample-token"'
        )
        self.assertIsNotNone(client)
        self.assertEqual(client.port, 12345)
        self.assertEqual(client.token, "sample-token")
        self.assertIsNone(_client_from_command_line('"C:/LeagueClientUx.exe" --app-port=999999'))

    def test_damage_formats_and_blank(self):
        self.assertEqual(parse_damage("12,345"), 12345)
        self.assertEqual(parse_damage("1.2万"), 12000)
        self.assertEqual(parse_damage("12.3k"), 12300)
        self.assertIsNone(parse_damage(""))
        with self.assertRaises(ValueError):
            parse_damage("-8")

    def test_paste_rejects_bad_number_and_duplicate_name(self):
        rows, invalid = parse_paste("Foo 18,560\nFoo 12,345\nBar 1,23")
        self.assertEqual(rows, [("Foo", 18560)])
        self.assertEqual(invalid, [2, 3])

    def test_grouping_preserves_every_player_and_damage(self):
        amounts = [18560, 14230, 8940, 6780, 21340]
        groups = balanced_groups(amounts)
        self.assertEqual(len(groups), len(amounts))
        self.assertTrue(all(group in range(3) for group in groups))
        self.assertEqual(set(groups), {0, 1, 2})
        totals = [sum(amount for amount, group in zip(amounts, groups) if group == i) for i in range(3)]
        self.assertEqual(sum(totals), sum(amounts))
        self.assertLess(max(totals) - min(totals), 10000)

    def test_position_groups_and_singleton_bonus(self):
        groups = ordered_groups()
        self.assertEqual(groups, [0, 0, 1, 2, 2])
        self.assertEqual(group_bonuses(groups), [1, 1, 2, 1, 1])
        self.assertEqual(group_bonuses(["A", "B", "B"]), [2, 1, 1])
        with self.assertRaises(ValueError):
            ordered_groups(4)

    def test_named_base_multipliers_require_the_full_riot_id(self):
        rules = {"示例队员甲#10001": "1.20", "ExampleB#10002": "1.20"}
        for name in ("示例队员甲#10001", "ExampleB#10002", " exampleb#10002 "):
            self.assertEqual(lookup_multiplier(name, rules), "1.20")
        for name in ("示例队员甲", "示例队员甲#12345", "Other#10002", ""):
            self.assertEqual(lookup_multiplier(name, rules), "1.00")

    def test_champion_selection_uses_slots_and_caches_public_names(self):
        client = LcuClient(1, "test-token")
        calls = []
        def fake_get(path):
            calls.append(path)
            if path.endswith("/session"):
                return {"gameId": 123, "myTeam": [
                    {"cellId": i, "summonerId": 100 + i, "championId": 81}
                    for i in (4, 0, 3, 1, 2)
                ]}
            if path.endswith("champion-summary.json"):
                return [{"id": 81, "name": "伊泽瑞尔"}]
            if "/summoners/" in path:
                i = int(path.rsplit("/", 1)[-1]) - 100
                return {"puuid": "player-" + str(i), "gameName": "Player" + str(i), "tagLine": "123"}
            raise AssertionError(path)
        client.get = fake_get
        for _ in range(2):
            data = client.champ_select()
            self.assertEqual([p.slot for p in data.players], [0, 1, 2, 3, 4])
            self.assertEqual([p.key for p in data.players], ["player-" + str(i) for i in range(5)])
            self.assertEqual(data.players[2].name, "Player2#123")
            self.assertEqual(data.players[2].champion, "伊泽瑞尔")
            self.assertEqual(data.phase, "ChampSelect")
            self.assertEqual(data.match_id, "123")
            self.assertTrue(all(p.damage is None for p in data.players))
        self.assertEqual(sum("/summoners/" in path for path in calls), 5)
        self.assertEqual(sum(path.endswith("champion-summary.json") for path in calls), 1)

    def test_champion_selection_waits_for_five_distinct_slots(self):
        client = LcuClient(1, "test-token")
        for team in ([{"cellId": i} for i in range(4)], [{"cellId": 0}] * 5):
            client.get = lambda _, team=team: {"myTeam": team}
            with self.assertRaises(ValueError):
                client.champ_select()

    def test_hidden_selection_slots_do_not_trigger_identity_lookups(self):
        client = LcuClient(1, "test-token")
        calls = []
        def fake_get(path):
            calls.append(path)
            if path.endswith("/session"):
                return {"myTeam": [{"cellId": i, "summonerId": 100 + i,
                                    "identityVisibility": "HIDDEN"} for i in range(5)]}
            raise AssertionError(path)
        client.get = fake_get
        self.assertEqual(len(client.champ_select().players), 5)
        self.assertEqual(len(calls), 1)

    def test_lobby_chat_resolves_current_room_among_other_conversations(self):
        client = LcuClient(12345, "sample-token")
        rooms = [
            {"id": "friend-chat", "type": "chat"},
            {"id": "end-room/one", "type": "postGame"},
            {"id": "previous", "type": "party"},
            {"id": "team/one", "pid": "room123@party", "type": "groupchat"},
        ]
        client.get = lambda path: {"/lol-lobby/v2/lobby": {"multiUserChatId": "room123"},
                                   "/lol-chat/v1/conversations": rooms}[path]
        with patch("damage_data.local_post") as post:
            self.assertTrue(client.send_lobby_message("本局伤害"))
        post.assert_called_once_with(12345, "/lol-chat/v1/conversations/team%2Fone/messages",
                                     "sample-token", {"body": "本局伤害", "type": "chat"})

    def test_lobby_chat_accepts_channel_claim_or_unique_party(self):
        client = LcuClient(12345, "sample-token")
        for lobby, room in [
            ({"mucJwtDto": {"channelClaim": "team"}}, {"id": "team", "type": "groupchat"}),
            ({"partyId": "team"}, {"pid": "team", "type": "party"}),
        ]:
            with self.subTest(lobby=lobby), patch("damage_data.local_post") as post:
                client.get = lambda path: lobby if path.endswith("/lobby") else [room]
                self.assertTrue(client.send_lobby_message("本局伤害"))
                self.assertEqual(post.call_args.args[1], "/lol-chat/v1/conversations/team/messages")

    def test_lobby_chat_does_not_fall_back_to_postgame_or_guess_an_ambiguous_party(self):
        client = LcuClient(12345, "sample-token")
        for lobby, rooms in [
            ({"multiUserChatId": "team"}, [{"id": "team", "type": "postGame"}]),
            ({"multiUserChatId": "team"}, [{"id": "previous", "type": "party"}]),
            ({"partyId": "team"}, [{"id": "one", "type": "party"}, {"id": "two", "type": "party"}]),
            ({"partyId": "team"}, [{"id": "friend", "type": "chat"}, {"id": "end", "type": "postGame"}]),
            (None, [{"id": "team", "type": "party"}]),
        ]:
            with self.subTest(lobby=lobby, rooms=rooms), patch("damage_data.local_post") as post:
                client.get = lambda path: lobby if path.endswith("/lobby") else rooms
                self.assertFalse(client.send_lobby_message("本局伤害"))
                post.assert_not_called()


    def test_match_data_contains_only_my_team(self):
        game = {
            "gameId": 9,
            "queueId": 2400,
            "participants": [
                {"participantId": 1, "teamId": 100, "championId": 81, "stats": {"totalDamageDealtToChampions": 1234}},
                {"participantId": 2, "teamId": 100, "championId": 103, "stats": {"totalDamageDealtToChampions": 2345}},
                {"participantId": 3, "teamId": 200, "championId": 22, "stats": {"totalDamageDealtToChampions": 9999}},
            ],
            "participantIdentities": [
                {"participantId": 1, "player": {"puuid": "mine", "summonerName": "Me"}},
                {"participantId": 2, "player": {"puuid": "pal", "summonerName": "Pal"}},
                {"participantId": 3, "player": {"puuid": "foe", "summonerName": "Foe"}},
            ],
        }
        match = match_team(game, {"puuid": "mine"})
        self.assertEqual([p.name for p in match.players], ["Me", "Pal"])
        self.assertEqual(sum(p.damage for p in match.players), 3579)

    def test_recent_match_skips_non_mayhem_games(self):
        game = {
            "gameId": 9,
            "queueId": 2400,
            "participants": [{"participantId": 1, "teamId": 100, "championId": 81, "stats": {"totalDamageDealtToChampions": 1234}}],
            "participantIdentities": [{"participantId": 1, "player": {"puuid": "mine", "summonerName": "Me"}}],
        }
        client = LcuClient(1, "test-token")
        paths = []

        def fake_get(path):
            paths.append(path)
            if path.endswith("current-summoner"):
                return {"puuid": "mine"}
            if "/matches?" in path:
                return {"games": {"games": [{"gameId": 10, "queueId": 450}, {"gameId": 9, "queueId": 2400}]}}
            if path.endswith("/games/9"):
                return game
            if path.endswith("champion-summary.json"):
                return [{"id": 81, "name": "Ezreal"}]
            raise AssertionError("unexpected endpoint")

        client.get = fake_get
        match = client.recent_damage()
        self.assertEqual(match.match_id, "9")
        self.assertEqual(match.players[0].champion, "Ezreal")
        self.assertTrue(any(path.endswith("/games/9") for path in paths))
        self.assertFalse(any(path.endswith("/games/10") for path in paths))

    def test_recent_match_does_not_load_another_mode(self):
        client = LcuClient(1, "test-token")
        client.get = lambda path: (
            {"puuid": "mine"}
            if path.endswith("current-summoner")
            else {"games": {"games": [{"gameId": 10, "queueId": 450}]}}
        )
        with self.assertRaisesRegex(ValueError, "未找到海克斯大乱斗"):
            client.recent_damage()


if __name__ == "__main__":
    unittest.main()
