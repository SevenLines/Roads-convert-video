import unittest
from unittest.mock import Mock, patch

from pages.track_folders import TrackFolderController


class TrackFolderControllerTests(unittest.TestCase):
    def setUp(self):
        self.win = Mock()
        self.current = (9, "road", "survey")
        self.engine = object()
        self.controller = TrackFolderController(
            self.win, lambda: self.current, lambda: self.engine,
        )

    @patch("pages.track_folders.QListWidgetItem")
    def test_show_folders_populates_existing_list_and_toggle(self, item_class):
        entries = [("survey", "C:/data", 9)]
        self.controller.show(entries)
        self.win.foldersList.clear.assert_called_once()
        self.win.foldersList.addItem.assert_called_once_with(item_class.return_value)
        self.win.btnOpenFolder.setEnabled.assert_called_once_with(True)
        item_class.return_value.setData.assert_called_once()

    def test_open_selected_falls_back_when_single_entry(self):
        self.win.foldersList.currentItem.return_value = None
        self.win.foldersList.count.return_value = 1
        item = Mock()
        self.win.foldersList.item.return_value = item
        self.controller.open_item = Mock()
        self.controller.open_selected()
        self.controller.open_item.assert_called_once_with(item)

    @patch("pages.track_folders.Trajectory.export", return_value=12)
    @patch("pages.track_folders.QFileDialog.getSaveFileName", return_value=("out.txt", ""))
    @patch("pages.track_folders.QMessageBox.information")
    def test_export_forwards_current_survey_and_engine(self, information, dialog, export):
        self.controller.export()
        export.assert_called_once_with(self.engine, 9, "road", "survey", "out.txt")
        information.assert_called_once()


if __name__ == "__main__":
    unittest.main()
