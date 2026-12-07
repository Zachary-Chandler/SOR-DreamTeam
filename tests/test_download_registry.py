"""Tests for download_registry.py's page reading: login form, export link, contact form.
HTML is modeled on the DPS pages. No network; run with: python3 -m unittest discover tests"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import download_registry as dr

LOGIN = """<form action="/Profile/Security/Login" method="post">
<input type="hidden" id="ReturnUrl" name="ReturnUrl" value="/Home/Export/Download">
<label for="UserName">Email Address or User ID</label><input type="text" id="UserName" name="UserName">
<label for="Password">Password</label><input type="password" id="Password" name="Password">
<input class="form-check-input" id="rememberPasswordCheck" type="checkbox" value="">
<button type="submit">Login</button>
<input name="__RequestVerificationToken" type="hidden" value="TOKEN123"></form>"""

DOWNLOAD = """<table><tr><td>Current Data</td><td>12/2/2026</td>
<td><a href="/Home/Export/DownloadFile?date=20261202&amp;exportcode=DATA-CURRENT">Download</a></td></tr>
<tr><td>Older</td><td><a href="/Home/Export/DownloadFile?date=20261128&amp;exportcode=DATA-CURRENT">Download</a></td></tr>
<tr><td>Social</td><td><a href="/Home/Export/DownloadFile?date=20261205&amp;exportcode=DATA-SOCIAL">Download</a></td></tr>
</table><a href="/Home/Export/DownloadExportInstructions">Instructions for Registry Download</a>"""

CONTACT = """<form action="/Profile/Contact/Save" method="post">
<label for="LastName">Last Name (Required)</label><input id="LastName" name="Contact.LastName">
<label for="FirstName">First Name (Required)</label><input id="FirstName" name="Contact.FirstName">
<label for="Org">Organization Name (Required)</label><input id="Org" name="Contact.Org">
<label for="Phone">Phone Number (Required)</label><input id="Phone" name="Contact.Phone">
<label for="Email">Email Address (Required)</label><input id="Email" name="Contact.Email">
<label for="Addr">Address (Required)</label><input id="Addr" name="Contact.Address">
<label for="City">City (Required)</label><input id="City" name="Contact.City">
<label for="State">State (Required)</label><select id="State" name="Contact.State">
  <option value="">Select</option><option value="OK">Oklahoma</option><option value="TX">Texas</option></select>
<label for="Zip">ZIP Code (Required)</label><input id="Zip" name="Contact.Zip">
<input name="__RequestVerificationToken" type="hidden" value="TOK"><button type="submit">Save</button></form>"""

ENV = {"SOR_CONTACT_LAST_NAME": "Doe", "SOR_CONTACT_FIRST_NAME": "Jane", "SOR_CONTACT_ORGANIZATION": "UNT",
       "SOR_CONTACT_PHONE": "5550100", "SOR_CONTACT_EMAIL": "jane@example.org", "SOR_CONTACT_ADDRESS": "1 Main St",
       "SOR_CONTACT_CITY": "Denton", "SOR_CONTACT_STATE": "Texas", "SOR_CONTACT_ZIP": "76201"}


class LoginPageTest(unittest.TestCase):
    def test_login_form_data_keeps_token_and_skips_checkbox(self):
        p = dr.parse(LOGIN)
        self.assertTrue(dr.is_login_page(p))
        data = dr.form_data(p.forms[0], {"UserName": "u", "Password": "p"})
        self.assertEqual(data, {"ReturnUrl": "/Home/Export/Download", "UserName": "u", "Password": "p",
                                "__RequestVerificationToken": "TOKEN123"})

    def test_download_page_is_not_login(self):
        self.assertFalse(dr.is_login_page(dr.parse(DOWNLOAD)))


class ExportLinkTest(unittest.TestCase):
    def test_picks_newest_current_data(self):
        url, date = dr.current_export_link(dr.parse(DOWNLOAD))
        self.assertEqual(date, "20261202")
        self.assertEqual(url, "https://sor.dps.texas.gov/Home/Export/DownloadFile?date=20261202&exportcode=DATA-CURRENT")

    def test_no_link(self):
        self.assertIsNone(dr.current_export_link(dr.parse("<p>Maintenance</p>")))


class ContactFormTest(unittest.TestCase):
    def test_found_and_filled_by_label(self):
        form = dr.contact_form(dr.parse(CONTACT))
        self.assertIsNotNone(form)
        data = dr.fill_contact(form, ENV)
        self.assertEqual(data["Contact.LastName"], "Doe")
        self.assertEqual(data["Contact.Address"], "1 Main St")
        self.assertEqual(data["Contact.State"], "TX")      # matched by the option's text
        self.assertEqual(data["__RequestVerificationToken"], "TOK")

    def test_missing_settings_are_named(self):
        form = dr.contact_form(dr.parse(CONTACT))
        env = dict(ENV, SOR_CONTACT_ZIP="", SOR_CONTACT_PHONE="")
        with self.assertRaises(dr.NeedsContact) as cm:
            dr.fill_contact(form, env)
        self.assertIn("SOR_CONTACT_PHONE", str(cm.exception))
        self.assertIn("SOR_CONTACT_ZIP", str(cm.exception))

    def test_unknown_state(self):
        form = dr.contact_form(dr.parse(CONTACT))
        with self.assertRaises(dr.NeedsContact):
            dr.fill_contact(form, dict(ENV, SOR_CONTACT_STATE="Atlantis"))

    def test_login_and_download_pages_are_not_contact_forms(self):
        self.assertIsNone(dr.contact_form(dr.parse(LOGIN)))
        self.assertIsNone(dr.contact_form(dr.parse(DOWNLOAD)))


if __name__ == "__main__":
    unittest.main()
