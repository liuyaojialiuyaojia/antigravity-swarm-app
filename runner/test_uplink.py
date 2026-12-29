import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import uplink  # noqa: E402


class StampTest(unittest.TestCase):
    def test_an_empty_wal_does_not_change_the_stamp(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "c.db")
            open(db, "w").write("x")
            s = types.SimpleNamespace(id="none", db_path=db, path=None, mine={})
            bare = uplink.stamp_of(s)
            open(db + "-wal", "w").close()  # what a reader opening the database leaves
            self.assertEqual(uplink.stamp_of(s), bare)
            open(db + "-wal", "w").write("frames")
            self.assertNotEqual(uplink.stamp_of(s), bare)


class ToSendTest(unittest.TestCase):
    items = [({"id": 1}, 11), ({"id": 2}, 22), ({"id": 3}, 33)]

    def test_only_new_and_changed_items_go(self):
        sent, first, digests = uplink.to_send(self.items, {"1": 11, "2": 20}, 2)
        self.assertEqual([it["id"] for it in sent], [2, 3])
        self.assertFalse(first)
        self.assertEqual(digests, {"1": 11, "2": 22, "3": 33})

    def test_delta_drops_stale_ids_only_on_a_matching_capable_mirror(self):
        before = {"1": 11, "2": 22, "old": 33}
        sent, first, _ = uplink.to_send(self.items, before, 3, can_remove=True)
        self.assertEqual((sent, first), ([{"id": 3}], False))
        self.assertTrue(uplink.to_send(self.items, before, 2, can_remove=True)[1])

    def test_byte_batches_keep_oversized_items_whole(self):
        row = {"text": "字" * 50000}
        large = {"text": "x" * uplink.CHUNK}
        self.assertEqual(list(uplink.batches([row, row, large])), [[row], [row], [large]])
        self.assertEqual(list(uplink.batches([])), [[]])

    def test_sync_wire_removes_only_on_last_chunk_and_rebuilds_interrupted_mirrors(self):
        for stamp, capable, rebuild in [("old", True, False), ("", True, True),
                                        ("other", True, True), ("old", False, True)]:
            store, session = mock.MagicMock(), mock.MagicMock()
            store.sessions = {"s": session}
            session.id, session.updated = "s", 1
            session.summary.return_value = {"updated": 1}
            session.detail.return_value = {"items": [{"id": str(i), "text": "x" * 200000} for i in range(2)]}
            manifest = {"stamps": {"s": stamp}, "counts": {"s": 1}, "removeItems": capable}
            sent = {"s": {"gone": 0}, "_stamps": {"s": "old"}}
            with mock.patch.object(uplink.runner, "STORE", store), mock.patch.object(uplink, "save_sent"), \
                    mock.patch.object(uplink, "load_sent", return_value=sent), mock.patch.object(sys, "argv", ["up", "m"]), \
                    mock.patch.object(uplink, "stamp_of", return_value="new"), \
                    mock.patch.object(uplink, "call", side_effect=[manifest, {"items": 1}, {"items": 2}]) as call:
                uplink.main()
            first, last = [c.args[2] for c in call.call_args_list[1:]]
            self.assertEqual(first["first"], rebuild)
            self.assertNotIn("remove", first)
            self.assertEqual(last.get("remove"), None if rebuild else ["gone"])
            self.assertEqual([first["stamp"], last["stamp"]], ["", "new"])
            self.assertEqual(sent["_stamps"]["s"], "new")
            self.assertEqual(set(sent["s"]), {"0", "1"})

    def test_nothing_changed_sends_no_items(self):
        sent, first, _ = uplink.to_send(self.items, {"1": 11, "2": 22, "3": 33}, 3)
        self.assertEqual((sent, first), ([], False))

    def test_everything_goes_when_swarmd_holds_something_else(self):
        for before, held in ((None, 3), ({"1": 11, "2": 22}, 5), ({"1": 11, "9": 99}, 2)):
            sent, first, _ = uplink.to_send(self.items, before, held)
            self.assertEqual((len(sent), first), (3, True), (before, held))


if __name__ == "__main__":
    unittest.main()
