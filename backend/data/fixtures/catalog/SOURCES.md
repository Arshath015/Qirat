# Catalog photo sources

All 50 photos in this folder come from **Pexels** (https://www.pexels.com), found with Pexels' public search
(rose gold ring, gold ring with diamonds, yellow gold necklace, gold bangle, diamond stud earrings, gold pendant, white gold ring,
emerald ring gold, ruby ring gold, gold chain necklace, sapphire ring, gold bracelet, gold hoop earrings and a few follow-ups)
and downloaded from the Pexels image CDN. No retailer photos, no Google Images, no Unsplash images.

## Files

- `raw/<SKU>.jpg`: the untouched downloads (900px wide; one is 1600px). Keep these: the catalog images can be rebuilt from them.
- `<SKU>.jpg`: what the app shows. Each raw photo is cut out from its background (rembg, model `isnet-general-use`), then the
  piece is centred on one plain light-grey backdrop, 800x800, same padding, soft contact shadow, so the 50 pieces read as one
  catalog. This is a modification of the original photos, which the Pexels License allows. A few raw photos were cropped to the
  piece first (listed in `scripts/normalize_catalog_images.py`).
- Rebuild: `python scripts/fetch_catalog_images.py` (raw), then `scripts/normalize_catalog_images.py` (needs rembg, see its header),
  then `python scripts/write_catalog_sources.py` (this file).
- Photos that show a hand or a neck were replaced with product-only photos of the same kind of piece.

## License (as stated by Pexels, https://www.pexels.com/license/)

The Pexels License: photos are free to use, including commercially, and attribution is not required. They may be modified.
Not allowed: selling unaltered copies, implying endorsement by a person or brand shown, or redistributing the photos on competing
stock-photo platforms.

Re-check the license page before the demo: it is Pexels' text, not ours, and it can change. Photographer names were not recorded
here (attribution is optional under this license); each link below opens the photo's page, which names the photographer.

The specs in `app/seed_catalog.py` (weights, karats, stone counts and sizes, making charges) are invented for the demo from what
each photo shows. They are not real stock, and a photo cannot show karat or carat weight.

| SKU | Pexels photo | Piece |
|---|---|---|
| SKU-1001 | [14466164](https://www.pexels.com/photo/14466164/) | Rose gold solitaire ring |
| SKU-1002 | [15491853](https://www.pexels.com/photo/15491853/) | White gold diamond eternity band |
| SKU-1003 | [15351791](https://www.pexels.com/photo/15351791/) | Yellow gold ruby ring |
| SKU-1004 | [38781489](https://www.pexels.com/photo/38781489/) | 22K yellow gold band with emerald accents |
| SKU-1005 | [2849742](https://www.pexels.com/photo/2849742/) | Rose gold halo ring |
| SKU-1006 | [32806535](https://www.pexels.com/photo/32806535/) | White gold sapphire ring |
| SKU-1007 | [19132380](https://www.pexels.com/photo/19132380/) | Rose gold pink sapphire halo cocktail ring |
| SKU-1008 | [33222151](https://www.pexels.com/photo/33222151/) | Rose gold diamond stacking ring set |
| SKU-1009 | [8306529](https://www.pexels.com/photo/8306529/) | Rose gold diamond flower cocktail ring |
| SKU-1010 | [8891951](https://www.pexels.com/photo/8891951/) | Two-tone pave diamond block ring |
| SKU-1011 | [17068457](https://www.pexels.com/photo/17068457/) | Rose gold halo diamond ring |
| SKU-1012 | [19525059](https://www.pexels.com/photo/19525059/) | Yellow gold diamond solitaire ring |
| SKU-1013 | [30541171](https://www.pexels.com/photo/30541171/) | Yellow gold diamond band ring |
| SKU-1014 | [30541187](https://www.pexels.com/photo/30541187/) | Yellow gold halo diamond ring |
| SKU-1015 | [29495766](https://www.pexels.com/photo/29495766/) | White gold emerald halo ring |
| SKU-1016 | [14934582](https://www.pexels.com/photo/14934582/) | Yellow gold emerald solitaire ring |
| SKU-1017 | [12002673](https://www.pexels.com/photo/12002673/) | 22K yellow gold ruby ring |
| SKU-1018 | [9953656](https://www.pexels.com/photo/9953656/) | White gold sapphire and diamond band |
| SKU-1019 | [15684184](https://www.pexels.com/photo/15684184/) | White gold toi et moi sapphire ring |
| SKU-1020 | [17971535](https://www.pexels.com/photo/17971535/) | White gold sapphire pave ring with diamond centre |
| SKU-1021 | [5014591](https://www.pexels.com/photo/5014591/) | White gold plain wedding band |
| SKU-1022 | [10361481](https://www.pexels.com/photo/10361481/) | Rose gold sapphire and diamond cocktail ring |
| SKU-2001 | [12155925](https://www.pexels.com/photo/12155925/) | 22K yellow gold chain |
| SKU-2002 | [4595723](https://www.pexels.com/photo/4595723/) | Yellow gold diamond necklace |
| SKU-2003 | [28976815](https://www.pexels.com/photo/28976815/) | 22K yellow gold long necklace |
| SKU-2004 | [32797482](https://www.pexels.com/photo/32797482/) | 18K gold open-drop pendant necklace |
| SKU-2005 | [7134458](https://www.pexels.com/photo/7134458/) | 18K gold necklace with pear diamond drop |
| SKU-2006 | [17833829](https://www.pexels.com/photo/17833829/) | 18K gold diamond flower pendant necklace |
| SKU-5001 | [18157532](https://www.pexels.com/photo/18157532/) | Yellow gold diamond teardrop pendant |
| SKU-5002 | [18157530](https://www.pexels.com/photo/18157530/) | Yellow gold diamond geometric pendant |
| SKU-5003 | [32780784](https://www.pexels.com/photo/32780784/) | 22K gold ruby flower pendant |
| SKU-5004 | [34444209](https://www.pexels.com/photo/34444209/) | Yellow gold mother-of-pearl pendant |
| SKU-5005 | [10217938](https://www.pexels.com/photo/10217938/) | 24K gold medallion pendant |
| SKU-5006 | [15947234](https://www.pexels.com/photo/15947234/) | 22K gold pendant |
| SKU-3001 | [34399145](https://www.pexels.com/photo/34399145/) | 21K yellow gold bracelet |
| SKU-3002 | [38827895](https://www.pexels.com/photo/38827895/) | 22K gold bangle set of three |
| SKU-3003 | [37485307](https://www.pexels.com/photo/37485307/) | 22K antique gold bangle set |
| SKU-3004 | [20493839](https://www.pexels.com/photo/20493839/) | 22K gold bangles with emerald accents |
| SKU-3005 | [12194316](https://www.pexels.com/photo/12194316/) | 18K thin gold bangle |
| SKU-3006 | [38827915](https://www.pexels.com/photo/38827915/) | 18K yellow gold open cuff bracelet |
| SKU-3007 | [20429577](https://www.pexels.com/photo/20429577/) | Rose gold mesh bangle pair |
| SKU-4001 | [10976654](https://www.pexels.com/photo/10976654/) | Rose gold diamond cluster earrings |
| SKU-4002 | [12194348](https://www.pexels.com/photo/12194348/) | 18K yellow gold hoop earrings |
| SKU-4003 | [28389453](https://www.pexels.com/photo/28389453/) | Yellow gold diamond solitaire studs |
| SKU-4004 | [35961143](https://www.pexels.com/photo/35961143/) | Yellow gold diamond studs |
| SKU-4005 | [25403216](https://www.pexels.com/photo/25403216/) | White gold diamond studs |
| SKU-4006 | [28389455](https://www.pexels.com/photo/28389455/) | White gold six-prong diamond studs |
| SKU-4007 | [5737290](https://www.pexels.com/photo/5737290/) | White gold halo diamond studs |
| SKU-4008 | [29193422](https://www.pexels.com/photo/29193422/) | Yellow gold heart studs with diamonds |
| SKU-4009 | [26592836](https://www.pexels.com/photo/26592836/) | 22K twisted gold hoops |
