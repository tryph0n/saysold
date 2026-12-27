"""One table for both sides: names.plain on the server and plain() on the phone must give the same answers."""

SAME = [
    ("Karim", "KARIM"), ("Karim", " karim "), ("Karim", "Ka\u200brim\u200f"), ("Abu Ali", "Abuali"), ("Abu Ali", "abu\u00a0ali"),
    ("Élie", "elie"), ("Élie", "E\u0301LIE"), ("José", "Jose"), ("ÖZLEM", "özlem"), ("İpek", "ipek"), ("ЮЛИЯ", "юлия"), ("ΝΙΚΟΣ", "νικος"),
    ("فاطمة", "فاطمه"), ("أحمد", "احمد"), ("إيمان", "ايمان"), ("آدم", "ادم"), ("مصطفى", "مصطفي"), ("علی", "علي"), ("کریم", "كريم"),
    ("فاطـــمة", "فاطمة"), ("مُحَمَّد", "محمد"), ("عبد الرحمن", "عبدالرحمن"), ("محل ٢", "محل 2"), ("محل ۲", "محل 2"), ("ﻛﺮﻳﻢ", "كريم"),
    ("Ｋａｒｉｍ", "karim"), ("Kar\x02im", "Karim"),
]
DIFFERENT = [
    ("Karim", "Karima"), ("Karim", "Karim Haddad"), ("Karim 2", "Karim 3"), ("Al-Khatib", "Al Khatib"), ("Karim", "كريم"),
    ("Nadia", "Nadine"), ("محل ٢", "محل ٣"), ("حسن", "حسين"), ("Ali (shop)", "Ali"),
]
