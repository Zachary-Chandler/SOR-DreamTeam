"""Tests for fetch_removal_emails.py: the DPS sender check, .env reading and the Gmail search.
No network and no database; run with: python3 -m unittest discover tests"""
import email
import email.policy
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import fetch_removal_emails as fr

GMAIL_AUTH = ("Authentication-Results: mx.google.com;\r\n"
              "       spf=pass (google.com: domain of txsor@dps.texas.gov designates 207.207.43.130 as permitted sender)"
              " smtp.mailfrom=TxSOR@dps.texas.gov;\r\n"
              "       dmarc=pass (p=NONE sp=NONE dis=NONE) header.from=dps.texas.gov\r\n")
BODY = "Record(s):\r\n    DOE,JANE   1980-01-02   99000001\r\n"


def make(auth=GMAIL_AUTH, sender="TxDPS Crime Records Service <TxSOR@dps.texas.gov>",
         subject="Removal from Texas Sex Offender Registry", extra=""):
    raw = (f"Delivered-To: someone@gmail.com\r\n{auth}{extra}Subject: {subject}\r\nFrom: {sender}\r\n"
           "To: someone@gmail.com\r\nMessage-ID: <test@txdpscrimerecords.org>\r\n"
           f"Date: 3 Oct 2026 10:18:18 -0500\r\nContent-Type: text/plain\r\n\r\n{BODY}")
    return email.message_from_bytes(raw.encode(), policy=email.policy.default)


class SenderCheckTest(unittest.TestCase):
    def test_genuine_dps_email_passes(self):
        ok, why = fr.check_sender(make())
        self.assertTrue(ok, why)

    def test_wrong_from_domain(self):
        ok, why = fr.check_sender(make(sender="TxSOR <txsor@evil.example>"))
        self.assertFalse(ok)
        self.assertIn("not @dps.texas.gov", why)

    def test_lookalike_domain(self):
        self.assertFalse(fr.check_sender(make(sender="TxSOR@dps.texas.gov.evil.example"))[0])

    def test_dmarc_fail(self):
        self.assertFalse(fr.check_sender(make(auth=GMAIL_AUTH.replace("dmarc=pass", "dmarc=fail")))[0])

    def test_no_gmail_auth_header(self):
        ok, why = fr.check_sender(make(auth=""))
        self.assertFalse(ok)
        self.assertIn("mx.google.com", why)

    def test_forged_auth_header_below_gmails_is_ignored(self):
        # Gmail's own header (first) says fail; a header the sender wrote further down says pass.
        failing = GMAIL_AUTH.replace("dmarc=pass", "dmarc=fail")
        ok, _ = fr.check_sender(make(auth=failing, extra=GMAIL_AUTH))
        self.assertFalse(ok)

    def test_first_auth_header_not_from_gmail(self):
        forged = GMAIL_AUTH.replace("mx.google.com;", "mx.evil.example;")
        self.assertFalse(fr.check_sender(make(auth=forged))[0])

    def test_wrong_subject(self):
        self.assertFalse(fr.check_sender(make(subject="Your weekly newsletter"))[0])


class DotenvTest(unittest.TestCase):
    def test_reads_values_without_overriding(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".env"
            p.write_text('# comment\nFR_TEST_A=one\nFR_TEST_B="two words"\nFR_TEST_C=keep\nnot a line\n')
            with mock.patch.dict(os.environ, {"FR_TEST_C": "already set"}):
                fr.load_dotenv(p)
                self.assertEqual(os.environ["FR_TEST_A"], "one")
                self.assertEqual(os.environ["FR_TEST_B"], "two words")
                self.assertEqual(os.environ["FR_TEST_C"], "already set")
            for k in ("FR_TEST_A", "FR_TEST_B"):
                os.environ.pop(k, None)


class GmailSearchTest(unittest.TestCase):
    def test_searches_dps_sender_and_reads_without_marking_read(self):
        imap = mock.MagicMock()
        imap.select.return_value = ("OK", [b"3"])
        imap.uid.side_effect = lambda cmd, *args: (
            ("OK", [b"7 9"]) if cmd == "SEARCH" else ("OK", [(b"7 (BODY[] {5}", b"RAW" + args[0]), b")"]))
        with mock.patch.object(fr.imaplib, "IMAP4_SSL", return_value=imap):
            box = fr.Gmail("me@gmail.com", "app-pass")
            raws = box.find(30)
        imap.login.assert_called_once_with("me@gmail.com", "app-pass")
        imap.select.assert_called_once_with('"[Gmail]/All Mail"', readonly=True)
        search = [c for c in imap.uid.call_args_list if c.args[0] == "SEARCH"][0]
        self.assertIn('FROM "TxSOR@dps.texas.gov"', search.args[2])
        fetches = [c.args[2] for c in imap.uid.call_args_list if c.args[0] == "FETCH"]
        self.assertEqual(fetches, ["(BODY.PEEK[])", "(BODY.PEEK[])"])
        self.assertEqual(raws, [b"RAW7", b"RAW9"])

    def test_falls_back_to_inbox(self):
        imap = mock.MagicMock()
        imap.select.side_effect = [("NO", [b"no such mailbox"]), ("OK", [b"1"])]
        with mock.patch.object(fr.imaplib, "IMAP4_SSL", return_value=imap):
            self.assertEqual(fr.Gmail("me@gmail.com", "x").mailbox, "INBOX")


if __name__ == "__main__":
    unittest.main()
