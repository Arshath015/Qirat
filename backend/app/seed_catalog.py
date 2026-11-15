"""The 50-piece sample stock catalog: specs invented for the demo (NOT real stock or prices), each tied to a real product
photo from Pexels (see data/fixtures/catalog/SOURCES.md). Specs were written from what each photo shows.

Row: (sku, pexels photo id, piece, karat, colour, weight_g, making rule, stones [(stone rate id, count, carat each)],
      name_en, name_ar, attrs)
"""
from __future__ import annotations

D, DV, RB, SP, EM = "pb_st_dia", "pb_st_dia_vs", "pb_st_ruby", "pb_st_sapphire", "pb_st_emerald"
R, N, BR, BG, E, P = "pb_mk_ring", "pb_mk_necklace", "pb_mk_bracelet", "pb_mk_bangle", "pb_mk_earrings", "pb_mk_pendant"

CATALOG = [
    # ---- rings
    ("SKU-1001", 14466164, "ring", 18, "rose", "5.250", R, [(DV, 1, "0.50")], "Rose gold solitaire ring", "خاتم سوليتير ذهب وردي", {"setting": "solitaire"}),
    ("SKU-1002", 15491853, "ring", 18, "white", "5.400", R, [(D, 9, "0.10")], "White gold diamond eternity band", "خاتم عدة ألماس ذهب أبيض", {"setting": "channel", "style": "eternity"}),
    ("SKU-1003", 15351791, "ring", 18, "yellow", "6.100", R, [(RB, 1, "0.80")], "Yellow gold ruby ring", "خاتم ياقوت ذهب أصفر", {"setting": "halo"}),
    ("SKU-1004", 38781489, "ring", 22, "yellow", "7.400", R, [(EM, 2, "0.03")], "22K yellow gold band with emerald accents", "خاتم ذهب أصفر عيار ٢٢ بلمسات زمرد", {}),
    ("SKU-1005", 2849742, "ring", 18, "rose", "4.200", R, [(D, 1, "0.25")], "Rose gold halo ring", "خاتم هالة ذهب وردي", {"setting": "halo"}),
    ("SKU-1006", 32806535, "ring", 18, "white", "3.900", R, [(SP, 1, "0.60")], "White gold sapphire ring", "خاتم ياقوت أزرق ذهب أبيض", {"setting": "bezel"}),
    ("SKU-1007", 19132380, "ring", 18, "rose", "7.800", R, [(SP, 1, "1.20"), (D, 24, "0.01")], "Rose gold pink sapphire halo cocktail ring", "خاتم كوكتيل ياقوت وردي ذهب وردي", {"setting": "halo"}),
    ("SKU-1008", 33222151, "ring", 18, "rose", "7.500", R, [(D, 16, "0.01")], "Rose gold diamond stacking ring set", "طقم خواتم متراصة ألماس ذهب وردي", {"setting": "pave", "style": "stackable"}),
    ("SKU-1009", 8306529, "ring", 18, "rose", "6.900", R, [(D, 24, "0.02")], "Rose gold diamond flower cocktail ring", "خاتم كوكتيل زهرة ألماس ذهب وردي", {"setting": "pave", "style": "floral"}),
    ("SKU-1010", 8891951, "ring", 18, "rose", "8.200", R, [(D, 30, "0.01")], "Two-tone pave diamond block ring", "خاتم كتلة ألماس بلونين", {"setting": "pave", "two_tone": True}),
    ("SKU-1011", 17068457, "ring", 18, "rose", "4.400", R, [(D, 1, "0.40"), (D, 18, "0.01")], "Rose gold halo diamond ring", "خاتم هالة ألماس ذهب وردي", {"setting": "halo"}),
    ("SKU-1012", 19525059, "ring", 18, "yellow", "3.900", R, [(D, 1, "0.35")], "Yellow gold diamond solitaire ring", "خاتم سوليتير ألماس ذهب أصفر", {"setting": "solitaire"}),
    ("SKU-1013", 30541171, "ring", 18, "yellow", "4.100", R, [(D, 14, "0.02")], "Yellow gold diamond band ring", "خاتم ألماس ذهب أصفر", {"setting": "channel"}),
    ("SKU-1014", 30541187, "ring", 18, "yellow", "5.600", R, [(D, 1, "0.50")], "Yellow gold halo diamond ring", "خاتم هالة ألماس ذهب أصفر", {"setting": "halo"}),
    ("SKU-1015", 29495766, "ring", 18, "white", "6.400", R, [(EM, 1, "1.20"), (D, 14, "0.02")], "White gold emerald halo ring", "خاتم زمرد بهالة ألماس ذهب أبيض", {"setting": "halo"}),
    ("SKU-1016", 14934582, "ring", 18, "yellow", "3.200", R, [(EM, 1, "0.30")], "Yellow gold emerald solitaire ring", "خاتم سوليتير زمرد ذهب أصفر", {"setting": "solitaire"}),
    ("SKU-1017", 12002673, "ring", 22, "yellow", "8.300", R, [(RB, 1, "1.00")], "22K yellow gold ruby ring", "خاتم ياقوت أحمر ذهب أصفر عيار ٢٢", {"setting": "bezel"}),
    ("SKU-1018", 9953656, "ring", 18, "white", "4.800", R, [(SP, 4, "0.20"), (D, 3, "0.10")], "White gold sapphire and diamond band", "خاتم ياقوت أزرق وألماس ذهب أبيض", {"setting": "prong"}),
    ("SKU-1019", 15684184, "ring", 18, "white", "4.500", R, [(SP, 2, "0.40"), (D, 10, "0.02")], "White gold toi et moi sapphire ring", "خاتم ياقوت أزرق مزدوج ذهب أبيض", {"setting": "prong", "style": "toi_et_moi"}),
    ("SKU-1020", 17971535, "ring", 18, "white", "7.200", R, [(D, 1, "0.50"), (SP, 30, "0.02")], "White gold sapphire pave ring with diamond centre", "خاتم ياقوت أزرق مرصع بألماس مركزي", {"setting": "pave"}),
    ("SKU-1021", 5014591, "ring", 18, "white", "6.300", R, [], "White gold plain wedding band", "دبلة ذهب أبيض", {}),
    ("SKU-1022", 10361481, "ring", 18, "rose", "5.800", R, [(SP, 2, "0.30"), (D, 1, "0.30"), (D, 10, "0.01")], "Rose gold sapphire and diamond cocktail ring", "خاتم كوكتيل ياقوت أزرق وألماس ذهب وردي", {"setting": "halo"}),
    # ---- necklaces
    ("SKU-2001", 12155925, "necklace", 22, "yellow", "18.500", N, [], "22K yellow gold chain", "سلسلة ذهب أصفر عيار ٢٢", {}),
    ("SKU-2002", 4595723, "necklace", 18, "yellow", "9.800", N, [(D, 1, "0.40")], "Yellow gold diamond necklace", "عقد ألماس ذهب أصفر", {}),
    ("SKU-2003", 28976815, "necklace", 22, "yellow", "14.200", N, [], "22K yellow gold long necklace", "عقد طويل ذهب أصفر عيار ٢٢", {}),
    ("SKU-2004", 32797482, "necklace", 18, "yellow", "4.200", N, [], "18K gold open-drop pendant necklace", "عقد بدلاية مفتوحة ذهب أصفر", {"style": "drop"}),
    ("SKU-2005", 7134458, "necklace", 18, "yellow", "5.800", N, [(D, 1, "0.30"), (D, 12, "0.01")], "18K gold necklace with pear diamond drop", "عقد بحجر ألماس كمثري ذهب أصفر", {"style": "drop"}),
    ("SKU-2006", 17833829, "necklace", 18, "yellow", "3.600", N, [(D, 1, "0.15")], "18K gold diamond flower pendant necklace", "عقد زهرة ألماس ذهب أصفر", {"style": "flower"}),
    # ---- pendants
    ("SKU-5001", 18157532, "pendant", 18, "yellow", "2.600", P, [(D, 1, "0.20")], "Yellow gold diamond teardrop pendant", "دلاية دمعة ألماس ذهب أصفر", {}),
    ("SKU-5002", 18157530, "pendant", 18, "yellow", "3.100", P, [(D, 9, "0.02")], "Yellow gold diamond geometric pendant", "دلاية هندسية ألماس ذهب أصفر", {"style": "geometric"}),
    ("SKU-5003", 32780784, "pendant", 22, "yellow", "5.400", P, [(RB, 1, "0.30")], "22K gold ruby flower pendant", "دلاية زهرة ياقوت أحمر ذهب عيار ٢٢", {"style": "floral"}),
    ("SKU-5004", 34444209, "pendant", 18, "yellow", "3.800", P, [("pb_st_pearl", 1, None)], "Yellow gold mother-of-pearl pendant", "دلاية صدف ذهب أصفر", {"style": "round"}),
    ("SKU-5005", 10217938, "pendant", 24, "yellow", "6.200", P, [], "24K gold medallion pendant", "دلاية ميدالية ذهب عيار ٢٤", {"style": "coin"}),
    ("SKU-5006", 15947234, "pendant", 22, "yellow", "7.500", P, [], "22K gold pendant", "دلاية ذهب عيار ٢٢", {}),
    # ---- bracelets and bangles
    ("SKU-3001", 34399145, "bracelet", 21, "yellow", "16.200", BR, [], "21K yellow gold bracelet", "سوار ذهب أصفر عيار ٢١", {}),
    ("SKU-3002", 38827895, "bangle", 22, "yellow", "30.000", BG, [], "22K gold bangle set of three", "طقم ثلاث أساور ذهب عيار ٢٢", {}),
    ("SKU-3003", 37485307, "bangle", 22, "yellow", "38.500", BG, [], "22K antique gold bangle set", "طقم أساور ذهب عيار ٢٢ بنقش تقليدي", {"style": "antique"}),
    ("SKU-3004", 20493839, "bangle", 22, "yellow", "34.000", BG, [(EM, 4, "0.05")], "22K gold bangles with emerald accents", "أساور ذهب عيار ٢٢ بلمسات زمرد", {"style": "textured"}),
    ("SKU-3005", 12194316, "bangle", 18, "yellow", "8.400", BG, [], "18K thin gold bangle", "إسورة رفيعة ذهب أصفر", {}),
    ("SKU-3006", 38827915, "bracelet", 18, "yellow", "12.600", BR, [], "18K yellow gold open cuff bracelet", "سوار مفتوح ذهب أصفر", {"style": "cuff"}),
    ("SKU-3007", 20429577, "bangle", 18, "rose", "24.000", BG, [], "Rose gold mesh bangle pair", "زوج أساور شبكية ذهب وردي", {"style": "mesh"}),
    # ---- earrings
    ("SKU-4001", 10976654, "earrings", 18, "rose", "3.400", E, [(D, 10, "0.03")], "Rose gold diamond cluster earrings", "حلق عنقودي ألماس ذهب وردي", {"setting": "cluster"}),
    ("SKU-4002", 12194348, "earrings", 18, "yellow", "3.600", E, [], "18K yellow gold hoop earrings", "حلق حلقات ذهب أصفر", {"style": "hoop"}),
    ("SKU-4003", 28389453, "earrings", 18, "yellow", "2.400", E, [(D, 2, "0.25")], "Yellow gold diamond solitaire studs", "حلق سوليتير ألماس ذهب أصفر", {"setting": "prong"}),
    ("SKU-4004", 35961143, "earrings", 18, "yellow", "2.800", E, [(D, 2, "0.50")], "Yellow gold diamond studs", "حلق ألماس ذهب أصفر", {"setting": "prong"}),
    ("SKU-4005", 25403216, "earrings", 18, "white", "2.100", E, [(D, 2, "0.30")], "White gold diamond studs", "حلق ألماس ذهب أبيض", {"setting": "prong"}),
    ("SKU-4006", 28389455, "earrings", 18, "white", "2.300", E, [(D, 2, "0.40")], "White gold six-prong diamond studs", "حلق ألماس بست مخالب ذهب أبيض", {"setting": "prong"}),
    ("SKU-4007", 5737290, "earrings", 18, "white", "2.600", E, [(D, 2, "0.20")], "White gold halo diamond studs", "حلق هالة ألماس ذهب أبيض", {"setting": "halo"}),
    ("SKU-4008", 29193422, "earrings", 18, "yellow", "1.900", E, [(D, 8, "0.01")], "Yellow gold heart studs with diamonds", "حلق قلب مرصع بالألماس ذهب أصفر", {"style": "heart"}),
    ("SKU-4009", 26592836, "earrings", 22, "yellow", "4.600", E, [], "22K twisted gold hoops", "حلق حلقات مجدولة ذهب عيار ٢٢", {"style": "hoop"}),
]

CATALOG_DIR = "data/fixtures/catalog"


def image_path(sku: str) -> str:
    return f"{CATALOG_DIR}/{sku}.jpg"
