"""High-risk labels in each supported UI language must not use ordinary grants."""
import unittest

from open_computeruse.risk import is_high_risk_delete_action, requires_confirmation


class LocalizedRiskTests(unittest.TestCase):
    def test_deletion_labels(self):
        for label in ("Delete", "删除文件", "刪除檔案", "削除", "삭제", "Löschen",
                      "Supprimer", "Elimina", "Удалить"):
            with self.subTest(label=label):
                self.assertTrue(is_high_risk_delete_action(label))
                self.assertTrue(requires_confirmation(label))

    def test_external_send_labels(self):
        for label in ("Send", "发送", "傳送", "送信", "보내기", "Senden",
                      "Envoyer", "Invia", "Отправить"):
            with self.subTest(label=label):
                self.assertTrue(requires_confirmation(label))

    def test_command_and_system_settings(self):
        for label in ("执行命令", "執行命令", "コマンドを実行", "명령 실행",
                      "Ausführen", "Exécuter", "Esegui", "Выполнить", "Execute",
                      "Systemeinstellungen", "Paramètres système", "Impostazioni di sistema",
                      "Системные настройки"):
            with self.subTest(label=label):
                self.assertTrue(requires_confirmation(label))

    def test_ordinary_labels(self):
        for label in ("Increment", "Scroll", "增加", "開く", "열기", "Öffnen", "Lire",
                      "Apri", "Открыть"):
            with self.subTest(label=label):
                self.assertFalse(requires_confirmation(label))
