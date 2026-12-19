import re


CORE = {
    "блядь": r"бля(?:д[ьиіюеєяствоамк]+|ть|т)?|бляд|бл[яе]дина",
    "хуй": (r"(?:на|ні|ни|по|від|от|до|за|о|пере|про|при|раз|рас|в|вы|ви|а|під|под|не|з|с|у|ох|наві|нах)?"
            r"ху[йяюеєёїи][а-яёіїєґ]*|ху[йл]о"),
    "пизда": r"[а-яіїєёґ]{0,7}п[иі]зд[а-яіїєёґ]*",
    "їбати": (r"(?:за|на|ви|вы|про|пере|при|по|до|от|від|раз|под|роз|в|у|об|з|съ|объ|долбо|довбо|заї|наї|распро|суко|еб|йоб)?"
              r"(?:їб|йоб|єб|еб|ёб|йеб|йіб)(?:[ауіиоеєёнылштць][а-яіїєёґ]*)?"
              r"|(?:долбо|довбо|раздолб|сказочн|зло|мозго|у|за|під|под|по|на|про|пере|во|роз|из|раз|об|в|с|з)"
              r"(?:йоб|ёб|їб)[а-яіїєёґ]*"),
}
OTHER = {
    "мудак": r"(?:мудак|мудил)[а-яіїєё]*",
    "сука": r"сук(?:а|и|у|ою|ой|ам|ами|ах)|суч(?:ка|ара|ки|ку|ий|ья|ьё|а|ок|ек|ина)",
    "гівно": r"(?:г[іо]вн|лайно|жоп|срак|курв|херн)[а-яіїєё]*",
    "образа": r"(?:деб[иі]л|[іи]д[іи]от|дурак|дурень|придурок|падло|паскуд|сволоч|покидьок|ублюдок|виродок)[а-яіїєё]*",
    "м’яка": r"бляха|чорт|чёрт|черти|хр[іе]н|хер|капец|капець|блін|блин|дурний|дурна",
}
PATTERNS = {k: re.compile(v) for k, v in (CORE | OTHER).items()}
WORD = re.compile(r"[а-яёіїєґ]+(?:-муха)?")
NEAR = re.compile(r"бля[тд]|[а-яіїєёґ]ху[йюя]|еба[лнт]|курвиметр|сукня|дебати|хустка|гребля|корабля|"
                  r"веб|учёб|учеб|рёбр|себе|хлеб|страхуй|сукач")
EXCLUDED = ("веб", "єбер", "учеб", "реба", "себ", "учёб", "стёб", "рёб", "погрёб", "потреб", "неб",
            "херсон", "ебей", "ебола", "ебон", "ебенов", "уебер", "уебаут", "перед", "курвиметр", "ебаю", "проебанкт")


def family(word):
    if word.startswith(EXCLUDED) or word in {"сучок", "їбатино", "приїблизно", "наебай"}:
        return None
    return next((key for key, pattern in PATTERNS.items() if pattern.fullmatch(word)), None)


def level(key):
    return "core" if key in CORE else "mild" if key == "м’яка" else "other"


def annotate(row):
    ref, asr = [WORD.findall((row[name] or "").lower()) for name in ("reference", "hypothesis")]
    forms = {word: key for word in set(ref + asr) if (key := family(word))}
    similar = sorted(w for w in set(ref + asr) - forms.keys() if w != "себе" and NEAR.search(w))
    levels = {level(key) for key in forms.values()}
    category = next((k for k in ("core", "other", "mild") if k in levels), "near" if similar else "background")
    events = []
    for token in row["words"] or []:
        for word in WORD.findall(token["word"].lower()):
            if word in forms and word in asr:
                events.append([word, forms[word], level(forms[word]), round(token["start"] * 1000),
                               round(token["end"] * 1000), "both" if word in ref else "asr_only"])
    return dict(category=category, agreement=any(level(forms[w]) == category for w in forms.keys() & set(ref) & set(asr)),
                ref=list(dict.fromkeys(w for w in ref if w in forms)), asr=list(dict.fromkeys(w for w in asr if w in forms)),
                similar=similar, events=events)
