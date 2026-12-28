# Arabic page: what is left before it is no longer a draft

1. Translate the texts that still show in English: 66 of 167 at the last build. `python site/build.py` gives the count and the list.
   39 have a machine proposal, marked `fuzzy` in `page.po`: read it, correct it, remove the mark. 27 are empty.
2. Get an answer from a trader on five trade words, then use the same word everywhere:
   pack (رزمة or سيري), on credit (بالدين or على الحساب), free at the port until (المهلة المجانية or بلا أرضية),
   which model is not selling (لا يُباع or ما عم ينباع), you still owe (بقي عليك or باقي على حسابك).
3. Run `python site/check_ar.py site/locale/ar/LC_MESSAGES/page.po` (it also needs gettext installed). It is noisy: judge each line.
4. Have the Arabic translated back into English by someone who has not seen the English, and compare.
5. Look at the page right to left, at 390 and 1280 px, light and dark: amounts, dates, Latin names, the calculator.
6. In `site/build.py`, set `"draft": False` for `ar`: the notice, the word "draft" and `noindex` go away.
