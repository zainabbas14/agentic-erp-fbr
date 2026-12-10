# Two-minute demo video

Record at 1366×768 in a clean browser profile, starting on the landing page of the live
demo. Speak over it; no music needed. Each line below is about 15 seconds.

1. **Landing page.** "This is an ERP for Pakistani distributors with FBR e-invoicing and a
   WhatsApp ordering agent. Anyone can try it: one click creates a private business."
   Click **Try the live demo**.
2. **Overview.** "Six weeks of sample data: sales trend, what customers owe, what's
   overdue, low stock, and the FBR status of every invoice." Hover a bar on the chart.
3. **WhatsApp inbox.** Open *Madina Cash & Carry*. "A customer ordered in Roman Urdu. The
   agent matched the products, priced them from the ERP with sales tax, checked stock and
   drafted a reply in the same language. Nothing is sent until I approve." Click
   **Confirm order & send reply**.
4. **Simulator.** Type `kal 5 carton oil aur 20 sugar chahiye` as a new customer and send.
   "It goes through the same signed webhook path Meta would call."
5. **Sales order → invoice.** Open the confirmed order, *Convert to invoice*, *Post*.
   "Posting is one transaction: number, stock, ledger, and the FBR queue."
6. **FBR.** Open the invoice: status moves to *accepted* with an FBR invoice number. Open
   *Print* to show the QR code. "This is a mock of PRAL's API built from FBR's spec; going
   live is a URL and a token."
7. **Ask your data.** Ask "who owes us the most?" "Answers come from read-only tools over
   the ledger, with the trace of every call."
8. **Close on GitHub.** README, the CI badge, `tests/test_demo.py` or the concurrency tests.
   "140 tests on real Postgres, row-level security between businesses, deployed on a free
   Oracle Cloud VM."
