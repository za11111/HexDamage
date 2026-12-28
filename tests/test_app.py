import csv
import json
import tempfile
import tkinter as tk
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from app import COLORS, DamageGroupingApp
from damage_data import GROUP_NAMES, MatchData, Player
from multiplier_settings import MultiplierSettings


NAMES = ["示例队员甲#10001", "ExampleB#10002", "示例队员名字比较长#10003", "队员四#100", "队员五#100"]
PRESETS = dict.fromkeys(NAMES[:3], "1.20")


def selection(game_id="777"):
    return MatchData([Player(f"id-{i}", name, "待选英雄", slot=i) for i, name in enumerate(NAMES)],
                     "选英雄名单（按客户端位置）", match_id=game_id, phase="ChampSelect")


class AppGroupingTests(unittest.TestCase):
    def setUp(self):
        self.settings_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.settings_directory.cleanup)
        self.settings_path = Path(self.settings_directory.name) / "倍率设置.json"
        MultiplierSettings(self.settings_path).save(PRESETS)
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = DamageGroupingApp(self.root, settings_path=self.settings_path)
        self.app.auto_chat_enabled.set(False)
        self.root.update_idletasks()

    def tearDown(self):
        for callback in self.root.tk.call("after", "info"):
            self.root.after_cancel(callback)
        self.root.destroy()

    def enter_selection(self, data=None):
        self.app.handle_auto_result("ChampSelect", data or selection(), None)

    def test_ranking_uses_counted_damage_and_follows_players_changing_groups(self):
        self.app.load_demo()
        first, second, third = self.app.ranking_rows
        self.assertEqual([r.frame.grid_info()["row"] for r in (first, second, third)], [1, 3, 2])
        player = self.app.rows[2]
        player.multiplier.set("2")
        self.assertEqual(second.frame.grid_info()["row"], 1)
        player.name.set("示例玩家#15")
        player.group.set(GROUP_NAMES[2])
        self.assertIn("示例玩家#15", third.roster["text"])
        self.assertEqual(second.badge["text"], "空组")
        for widget in (player.name_entry, player.damage_entry, player.counted_label, third.roster):
            self.assertEqual(str(widget.cget("foreground")), COLORS[2])
        self.app.remove_row(player)
        self.assertNotIn("示例玩家#15", third.roster["text"])

    def test_ranking_distinguishes_unknown_and_zero_and_handles_ties(self):
        self.enter_selection()
        first, second, third = self.app.ranking_rows
        self.assertEqual(first.names, tuple(NAMES[:2]))
        self.assertTrue(all(row.badge["text"] == "待齐" for row in self.app.ranking_rows))
        for row in self.app.rows:
            row.damage.set("100")
        self.assertEqual(first.badge["text"], second.badge["text"])
        self.assertIn("并列", first.badge["text"])
        self.assertEqual(third.badge["text"], "第 3 名")
        self.app.rows[0].damage.set("")
        self.assertIn("1/2", first.badge["text"])
        self.assertEqual(first.frame.grid_info()["row"], 3)
        self.app.rows[0].damage.set("0")
        self.assertEqual(first.badge["text"], "第 3 名")

    def test_bomb_requires_three_complete_groups_and_strict_lead_then_tracks_new_leader(self):
        self.app.load_demo()
        first, second, third = self.app.ranking_rows
        self.app.rows[0].damage.set("53650")  # 67,880 - 17,880 = 50,000
        self.assertFalse(any(row.bomb.winfo_manager() for row in self.app.ranking_rows))
        self.app.rows[0].damage.set("53651")
        self.assertEqual(first.bomb.winfo_manager(), "grid")
        self.app.rows[3].damage.set("150000")
        self.assertFalse(first.bomb.winfo_manager())
        self.assertEqual(third.bomb.winfo_manager(), "grid")
        for value in ("oops", ""):
            self.app.rows[2].damage.set(value)
            self.assertFalse(third.bomb.winfo_manager())
        self.app.remove_row(self.app.rows[2])
        self.assertFalse(third.bomb.winfo_manager())

    def test_bomb_settings_apply_immediately_without_resetting_manual_multipliers(self):
        self.app.load_demo()
        self.app.rows[0].multiplier.set("1.2")
        self.app.settings_button.invoke()
        dialog = self.app.settings_dialog
        dialog.bomb_threshold.set("-1")
        dialog.save_button.invoke()
        self.assertTrue(dialog.winfo_exists())
        self.assertIn("炸弹", dialog.error.get())
        dialog.bomb_threshold.set("1w")
        dialog.save_button.invoke()
        self.assertEqual(self.app.rows[0].multiplier.get(), "1.2")
        self.assertTrue(self.app.ranking_rows[0].bomb.winfo_manager())
        saved = MultiplierSettings(self.settings_path)
        self.assertEqual(saved.load(), PRESETS)
        self.assertEqual(saved.bomb_threshold, 10000)

    def test_settings_dialog_edits_adds_and_deletes_rules_and_recalculates_current_players(self):
        self.enter_selection()
        for row in self.app.rows:
            row.damage.set("100")
        groups = [row.group.get() for row in self.app.rows]
        self.app.settings_button.invoke()
        dialog = self.app.settings_dialog
        self.assertEqual(len(dialog.rows), 3)
        dialog.rows[0][1].set("1.5")
        dialog.remove_row(dialog.rows[1])
        dialog.add_row(NAMES[3], "125%")
        dialog.save_button.invoke()
        self.assertFalse(dialog.winfo_exists())
        self.assertEqual(MultiplierSettings(self.settings_path).load(), {
            NAMES[0]: "1.50", NAMES[2]: "1.20", NAMES[3]: "1.25",
        })
        self.assertEqual([row.group.get() for row in self.app.rows], groups)
        self.assertEqual([row.damage.get() for row in self.app.rows], ["100"] * 5)
        self.assertEqual([row.counted.get() for row in self.app.rows], ["150", "100", "240", "125", "100"])
        self.enter_selection()
        self.assertEqual(self.app.rows[0].multiplier.get(), "1.50")
        result = MatchData([replace(p, damage=200, slot=None) for p in reversed(selection().players)],
                           "结算数据", match_id="777")
        self.app.apply_match(result)
        self.assertEqual(self.app.rows[0].counted.get(), "300")
        self.assertEqual(self.app.rows[3].counted.get(), "250")

    def test_saved_settings_are_loaded_when_starting_another_app(self):
        self.app.save_multiplier_settings({NAMES[0]: "1.75"})
        for callback in self.root.tk.call("after", "info"):
            self.root.after_cancel(callback)
        self.root.destroy()
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = DamageGroupingApp(self.root, settings_path=self.settings_path)
        self.app.auto_chat_enabled.set(False)
        self.root.update_idletasks()
        self.app.apply_match(selection())
        self.assertEqual(self.app.rows[0].multiplier.get(), "1.75")
        self.assertEqual(self.app.rows[1].multiplier.get(), "1.00")

    def test_deleting_all_rules_removes_the_original_three_presets(self):
        self.enter_selection()
        self.app.open_multiplier_settings()
        dialog = self.app.settings_dialog
        for record in list(dialog.rows):
            dialog.remove_row(record)
        dialog.save()
        self.assertEqual(MultiplierSettings(self.settings_path).load(), {})
        self.assertEqual([row.multiplier.get() for row in self.app.rows], ["1.00"] * 5)
        self.enter_selection()
        self.assertEqual([row.multiplier.get() for row in self.app.rows], ["1.00"] * 5)

    def test_invalid_or_duplicate_setting_keeps_the_dialog_open_and_does_not_save(self):
        self.app.open_multiplier_settings()
        dialog = self.app.settings_dialog
        dialog.rows[0][1].set("bad")
        dialog.save()
        self.assertTrue(dialog.winfo_exists())
        self.assertIn("无效", dialog.error.get())
        self.assertEqual(self.app.settings.rules, PRESETS)
        self.assertEqual(MultiplierSettings(self.settings_path).load(), PRESETS)
        dialog.rows[0][1].set("1.2")
        duplicate = dialog.add_row(" exampleb#10002 ", "1.5")
        dialog.save()
        self.assertIn("重复", dialog.error.get())
        self.assertEqual(MultiplierSettings(self.settings_path).load(), PRESETS)
        dialog.remove_row(duplicate)
        dialog.rows[0][1].set("")
        dialog.save()
        self.assertIn("不能为空", dialog.error.get())
        dialog.destroy()

    def test_cancel_leaves_configuration_unchanged_and_current_names_can_be_added_once(self):
        self.enter_selection()
        self.app.open_multiplier_settings()
        dialog = self.app.settings_dialog
        dialog.add_current_players()
        dialog.add_current_players()
        self.assertEqual(len(dialog.rows), 5)
        dialog.rows[0][1].set("1.6")
        dialog.destroy()
        self.assertEqual(MultiplierSettings(self.settings_path).load(), PRESETS)
        self.assertEqual(self.app.settings.rules, PRESETS)
        self.assertEqual(self.app.rows[0].multiplier.get(), "1.20")

    def test_settings_save_failure_preserves_table_and_displays_the_error(self):
        self.enter_selection()
        self.app.open_multiplier_settings()
        dialog = self.app.settings_dialog
        dialog.rows[0][1].set("1.8")
        with patch.object(self.app.settings, "save", side_effect=PermissionError("文件被占用")):
            dialog.save()
        self.assertTrue(dialog.winfo_exists())
        self.assertIn("文件被占用", dialog.error.get())
        self.assertEqual(self.app.rows[0].multiplier.get(), "1.20")
        dialog.destroy()

    def test_entering_selection_assigns_three_groups_and_stacks_bonuses(self):
        self.enter_selection()
        self.assertEqual(len(self.app.group_totals), 3)
        self.assertEqual([r.group.get() for r in self.app.rows], [GROUP_NAMES[i] for i in [0, 0, 1, 2, 2]])
        self.assertEqual([r.multiplier.get() for r in self.app.rows], ["1.20"] * 3 + ["1.00"] * 2)
        for row in self.app.rows:
            row.damage.set("100")
        self.assertEqual([r.counted.get() for r in self.app.rows], ["120", "120", "240", "100", "100"])
        self.assertEqual([v.get() for v in self.app.group_totals], ["240", "240", "200"])
        self.assertEqual(self.app.snapshot()["total"], 680)

    def test_repeated_selection_refresh_preserves_manual_group_and_multiplier(self):
        self.enter_selection()
        self.app.rows[0].group.set(GROUP_NAMES[2])
        self.app.rows[0].multiplier.set("1.5")
        updated = replace(selection(), players=[replace(p, champion="新英雄") for p in selection().players])
        self.enter_selection(updated)
        self.assertEqual(self.app.draft_generation, 1)
        self.assertEqual(self.app.rows[0].group.get(), GROUP_NAMES[2])
        self.assertEqual(self.app.rows[0].multiplier.get(), "1.5")
        self.assertEqual(self.app.rows[0].champion.get(), "新英雄")

    def test_a_new_selection_with_same_roster_starts_fresh(self):
        self.enter_selection(selection(""))
        self.app.rows[0].multiplier.set("1.5")
        self.app.handle_auto_result("Lobby", None, None)
        self.enter_selection(selection(""))
        self.assertEqual(self.app.draft_generation, 2)
        self.assertEqual(self.app.rows[0].multiplier.get(), "1.20")

    def test_identity_completion_applies_presets_without_losing_manual_edits(self):
        data = replace(selection(), players=[Player(f"champ-slot-{i}", f"第 {i + 1} 位队员", slot=i) for i in range(5)])
        self.enter_selection(data)
        self.app.rows[1].multiplier.set("1.6")
        self.app.rows[2].damage.set("100")
        self.enter_selection()
        self.assertEqual(self.app.draft_generation, 1)
        self.assertEqual(self.app.rows[0].multiplier.get(), "1.20")
        self.assertEqual(self.app.rows[1].multiplier.get(), "1.6")
        self.assertEqual(self.app.rows[2].multiplier.get(), "1.20")
        self.assertEqual(self.app.rows[2].counted.get(), "240")

    def test_recent_match_keeps_selection_order_when_participants_are_reversed(self):
        self.enter_selection()
        self.app.rows[0].multiplier.set("1.5")
        result = MatchData([replace(p, damage=100, slot=None) for p in reversed(selection().players)],
                           "结算数据", match_id="777")
        self.app.apply_match(result)
        self.assertEqual([r.name.get() for r in self.app.rows], NAMES)
        self.assertEqual([r.group.get() for r in self.app.rows], [GROUP_NAMES[i] for i in [0, 0, 1, 2, 2]])
        self.assertEqual(self.app.rows[0].multiplier.get(), "1.5")
        self.assertEqual(self.app.rows[2].counted.get(), "240")
        self.app.apply_match(result)
        self.assertEqual(self.app.rows[2].counted.get(), "240")

    def test_live_roster_preserves_manual_damage_when_the_identity_key_changes(self):
        self.enter_selection()
        self.app.rows[2].damage.set("100")
        live = MatchData([replace(p, key=p.name, slot=None) for p in reversed(selection().players)], "对局名单")
        self.app.apply_match(live)
        self.assertEqual(self.app.rows[2].name.get(), NAMES[2])
        self.assertEqual(self.app.rows[2].damage.get(), "100")
        self.assertEqual(self.app.rows[2].counted.get(), "240")

    def test_background_monitor_applies_selection_without_a_button_click(self):
        from types import SimpleNamespace
        client = SimpleNamespace(get=lambda _: "ChampSelect", champ_select=selection)
        def quit_when_grouped():
            if self.app.draft_generation:
                self.root.quit()
            else:
                self.root.after(20, quit_when_grouped)
        with patch("app.LcuClient.connect", return_value=client):
            self.root.after(3000, self.root.quit)
            self.root.after(20, quit_when_grouped)
            self.root.mainloop()
        self.assertEqual(self.app.draft_generation, 1)
        self.assertEqual([r.name.get() for r in self.app.rows], NAMES)

    def test_game_end_automatically_loads_only_the_active_game_damage(self):
        self.enter_selection()
        self.app.handle_auto_result("InProgress", None, None, game_id="777")
        self.assertTrue(self.app.auto_damage_pending)
        self.assertEqual(self.app.draft_match_id, "777")
        stale = MatchData([replace(p, damage=999, slot=None) for p in selection().players],
                          "旧结算", match_id="666")
        self.app.handle_auto_result("EndOfGame", stale, None, game_id="777")
        self.assertTrue(self.app.auto_damage_pending)
        self.assertTrue(all(not row.damage.get() for row in self.app.rows))
        result = MatchData([replace(p, damage=100, slot=None) for p in reversed(selection().players)],
                           "本局结算", match_id="777")
        self.app.handle_auto_result("EndOfGame", result, None, game_id="777")
        self.assertFalse(self.app.auto_damage_pending)
        self.assertTrue(self.app.auto_damage_succeeded)
        self.assertEqual(self.app.rows[2].counted.get(), "240")
        self.assertEqual([v.get() for v in self.app.group_totals], ["240", "240", "200"])

    def test_auto_damage_can_match_gameflow_id_if_tool_started_midgame(self):
        self.app.handle_auto_result("InProgress", None, None, game_id="888")
        result = MatchData([replace(p, damage=50, slot=None) for p in selection().players],
                           "本局结算", match_id="888")
        self.app.handle_auto_result("EndOfGame", result, None, game_id="888")
        self.assertTrue(self.app.auto_damage_succeeded)
        self.assertEqual(len(self.app.rows), 5)
        self.assertEqual(sum(int(row.counted.get().replace(",", "")) for row in self.app.rows), 340)

    def test_background_monitor_reads_damage_after_end_of_game(self):
        from types import SimpleNamespace
        state = {"phase": "InProgress", "reads": 0}
        result = MatchData([replace(p, damage=100, slot=None) for p in selection().players],
                           "本局结算", match_id="777")
        def get(path):
            if path.endswith("gameflow-phase"):
                return state["phase"]
            if path.endswith("/session"):
                return {"gameData": {"gameId": 777}}
            raise AssertionError(path)
        def recent_damage():
            state["reads"] += 1
            return result
        client = SimpleNamespace(get=get, champ_select=selection, recent_damage=recent_damage)
        self.enter_selection()
        def quit_when_loaded():
            if self.app.auto_damage_succeeded:
                self.root.quit()
            else:
                self.root.after(20, quit_when_loaded)
        with patch("app.LcuClient.connect", return_value=client):
            self.app.poll_champ_select()
            self.root.after(200, lambda: state.update(phase="EndOfGame"))
            self.root.after(3500, self.root.quit)
            self.root.after(20, quit_when_loaded)
            self.root.mainloop()
        self.assertTrue(self.app.auto_damage_succeeded)
        self.assertGreaterEqual(state["reads"], 1)
        self.assertEqual(self.app.rows[2].counted.get(), "240")

    def test_auto_chat_sends_group_damage_once_after_confirmation(self):
        from types import SimpleNamespace
        self.enter_selection()
        for row in self.app.rows:
            row.damage.set("100")
        self.app.match_id = "777"
        self.app.auto_chat_enabled.set(True)
        sender = SimpleNamespace(send_lobby_message=lambda message: sent.append(message) or True)
        sent = []
        def start_again():
            self.app.start_auto_chat("777")
        with patch("app.LcuClient.connect", return_value=sender):
            self.app.start_auto_chat("777")
            self.root.after(20, start_again)
            self.root.after(500, self.root.quit)
            self.root.mainloop()
        self.assertEqual(len(sent), 1)
        self.assertIn("第 1 组: 240", sent[0])
        self.assertIn("第 2 组: 240", sent[0])
        self.assertIn("第 3 组: 200", sent[0])
        self.assertEqual(self.app.auto_chat_sent_for, "777")

    def test_old_chat_retry_cannot_send_into_a_new_match(self):
        self.enter_selection()
        self.app.auto_chat_enabled.set(True)
        with patch.object(self.root, "after") as after, patch.object(self.app, "begin_chat_send") as send:
            self.app.handle_chat_result("777", "777", False, None)
            retry = after.call_args.args[1]
            self.enter_selection(selection("888"))
            for row in self.app.rows:
                row.damage.set("100")
            retry()
            send.assert_not_called()


    def test_delayed_damage_in_lobby_retries_only_until_the_party_receives_it(self):
        self.enter_selection()
        self.app.auto_chat_enabled.set(True)
        self.app.handle_auto_result("InProgress", None, None, game_id="777")
        result = MatchData([replace(p, damage=100) for p in selection().players], "本局战绩", match_id="777")
        client = Mock()
        client.send_lobby_message.side_effect = [False, True]
        with patch("app.LcuClient.connect", return_value=client), patch.object(self.root, "after") as after:
            self.app.handle_auto_result("Lobby", replace(result, match_id="666"), None)
            client.send_lobby_message.assert_not_called()
            self.app.handle_auto_result("Lobby", result, None)
            self.app.handle_chat_result(*self.app.chat_events.get(timeout=2))
            self.assertIn("等待组队大厅", self.app.chat_status.get())
            retry = after.call_args.args[1]
            retry()
            self.app.handle_chat_result(*self.app.chat_events.get(timeout=2))
            retry()
            self.assertEqual(client.send_lobby_message.call_count, 2)
            self.assertIn("已发送到组队大厅", self.app.chat_status.get())

    def test_switching_to_demo_discards_pending_lobby_retry(self):
        self.enter_selection()
        self.app.auto_chat_enabled.set(True)
        with patch.object(self.root, "after") as after, patch.object(self.app, "begin_chat_send") as send:
            self.app.handle_chat_result("777", "777", False, None)
            retry = after.call_args.args[1]
            self.app.load_demo()
            retry()
            send.assert_not_called()

    def test_send_button_sends_current_statistics_even_when_auto_is_off_or_already_sent(self):
        self.enter_selection()
        for row in self.app.rows:
            row.damage.set("100")
        self.app.auto_chat_sent_for = "777"
        client = Mock()
        client.send_lobby_message.return_value = True
        with patch("app.LcuClient.connect", return_value=client):
            self.app.send_button.invoke()
            self.assertTrue(self.app.chat_busy)
            self.assertTrue(self.app.send_button.instate(["disabled"]))
            self.app.send_damage_stats()
            result = self.app.chat_events.get(timeout=2)
            self.app.handle_chat_result(*result)
        client.send_lobby_message.assert_called_once()
        message = client.send_lobby_message.call_args.args[0]
        self.assertIn("第 1 组: 240", message)
        self.assertIn("第 2 组: 240", message)
        self.assertIn("第 3 组: 200", message)
        self.assertFalse(self.app.chat_busy)
        self.assertTrue(self.app.send_button.instate(["!disabled"]))
        self.assertIn("已发送", self.app.chat_status.get())
        previous_status = self.app.chat_status.get()
        self.app.handle_auto_result("EndOfGame", None, None)
        self.assertEqual(self.app.chat_status.get(), previous_status)

    def test_manual_send_blocks_incomplete_and_invalid_data_before_connecting(self):
        self.enter_selection()
        with patch("app.LcuClient.connect") as connect, patch("app.messagebox.showinfo") as info:
            self.app.send_damage_stats()
            self.assertIn("未填写", self.app.chat_status.get())
            self.app.rows[0].damage.set("bad")
            self.app.send_damage_stats()
            self.assertIn("格式错误", self.app.chat_status.get())
        self.assertEqual(info.call_count, 2)
        connect.assert_not_called()

    def test_manual_send_missing_room_or_failure_shows_result_and_can_retry(self):
        self.enter_selection()
        for row in self.app.rows:
            row.damage.set("100")
        client = Mock()
        client.send_lobby_message.side_effect = [False, RuntimeError("客户端连接中断"), True]
        with patch("app.LcuClient.connect", return_value=client):
            self.app.send_damage_stats()
            self.app.handle_chat_result(*self.app.chat_events.get(timeout=2))
            self.assertIn("未找到组队大厅聊天", self.app.chat_status.get())
            self.assertFalse(self.app.chat_busy)
            self.app.send_damage_stats()
            self.app.handle_chat_result(*self.app.chat_events.get(timeout=2))
            self.assertIn("客户端连接中断", self.app.chat_status.get())
            self.assertTrue(self.app.send_button.instate(["!disabled"]))
            self.app.send_damage_stats()
            self.app.handle_chat_result(*self.app.chat_events.get(timeout=2))
            self.assertIn("已发送", self.app.chat_status.get())
        self.assertEqual(client.send_lobby_message.call_count, 3)

    def test_an_older_match_does_not_reuse_current_selection_groups(self):
        self.enter_selection()
        self.app.rows[0].group.set(GROUP_NAMES[2])
        older = MatchData([replace(p, damage=100, slot=None) for p in selection().players],
                          "历史结算", match_id="666")
        self.app.apply_match(older)
        self.assertEqual(self.app.rows[0].group.get(), GROUP_NAMES[0])
        self.assertIsNone(self.app.display_draft_generation)

    def test_unknown_damage_teammate_counts_but_empty_rows_do_not(self):
        self.app.rows[0].name.set("Alpha#1")
        self.app.rows[0].damage.set("100")
        self.assertEqual(self.app.rows[0].counted.get(), "200")
        self.app.rows[1].name.set("Beta#2")
        self.assertEqual(self.app.rows[0].counted.get(), "100")
        self.app.rows[1].name.set("")
        self.assertEqual(self.app.rows[0].counted.get(), "200")

    def test_combined_multiplier_rounds_once_and_matches_exports(self):
        self.enter_selection()
        row = self.app.rows[2]
        row.multiplier.set("1.25")
        row.damage.set("1")
        self.assertEqual(row.counted.get(), "3")
        data = self.app.snapshot()
        self.assertEqual(data["players"][2]["solo_multiplier"], 2)
        self.assertEqual(data["players"][2]["effective_multiplier"], "2.50")
        self.assertEqual(data["group_totals"][GROUP_NAMES[1]], 3)
        with tempfile.TemporaryDirectory() as folder:
            for kind in ("csv", "json"):
                path = Path(folder) / ("export." + kind)
                with patch("app.filedialog.asksaveasfilename", return_value=str(path)):
                    self.app.export(kind)
            exported = json.loads((Path(folder) / "export.json").read_text(encoding="utf-8"))
            self.assertEqual(exported["total"], 3)
            with (Path(folder) / "export.csv").open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.reader(handle))
            self.assertEqual(rows[3][3:7], ["1.25", "2", "2.50", "3"])

    def test_typing_a_configured_name_applies_the_default_multiplier(self):
        self.app.rows[0].name.set(NAMES[0])
        self.assertEqual(self.app.rows[0].multiplier.get(), "1.20")
        self.app.rows[0].name.set("示例队员甲#00000")
        self.assertEqual(self.app.rows[0].multiplier.get(), "1.00")

    def test_disabling_auto_ignores_selection_and_connection_errors_do_not_reset_it(self):
        self.app.auto_enabled.set(False)
        self.enter_selection()
        self.assertEqual(self.app.draft_generation, 0)
        self.app.auto_enabled.set(True)
        self.enter_selection()
        self.app.handle_auto_result(None, None, "连接暂时中断")
        self.enter_selection()
        self.assertEqual(self.app.draft_generation, 1)


if __name__ == "__main__":
    unittest.main()
