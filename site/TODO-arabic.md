# Arabic page: what is left before it is no longer a draft

1. Proofread all of `page.po`. No text shows in English any more, but all the Arabic is a machine draft
   that no fluent reader has read, including the texts written for the new page on 29 December 2026.
   The app screens on the page (`docs/screens/`, written by `site/screens.py`) are in English only.
2. Get an answer from a trader on five trade words, then use the same word everywhere:
   pack (رزمة or سيري), on credit (بالدين or على الحساب), free at the port until (المهلة المجانية or بلا أرضية),
   which model is not selling (لا يُباع or ما عم ينباع), you still owe (بقي عليك or باقي على حسابك).
3. Run `python site/check_ar.py site/locale/ar/LC_MESSAGES/page.po` (it also needs gettext installed). It is noisy: judge each line.
4. Have the Arabic translated back into English by someone who has not seen the English, and compare.
5. Look at the page right to left, at 390 and 1440 px, light and dark: amounts, dates, Latin names.
6. In `site/build.py`, set `"draft": False` for `ar`: the notice and `noindex` go away.
