"""Customer-facing copy in English, Hinglish (Roman), Hindi (Devanagari) and Tamil (Tamil script).

Every templated bot message comes from here, including every read-back, confirmation and outcome. The LLM only writes
replies to general questions and small talk, and those pass the same promise filter (safety.is_safe_outbound).
The copy deliberately avoids refund/discount/free-delivery words even when declining.
"""
from __future__ import annotations

import re
from datetime import date

LANGS = ("en", "hinglish", "hi", "ta")

_WEEKDAYS = {
    "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    "hinglish": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "hi": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"],
    "ta": ["திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"],
}
_MONTHS = {
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "hi": ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"],
    "ta": ["ஜனவரி", "பிப்ரவரி", "மார்ச்", "ஏப்ரல்", "மே", "ஜூன்", "ஜூலை", "ஆகஸ்ட்", "செப்டம்பர்", "அக்டோபர்", "நவம்பர்", "டிசம்பர்"],
}
_MONTHS["hinglish"] = _MONTHS["en"]

SLOTS = {
    "en": {"morning": "morning (9am-12pm)", "afternoon": "afternoon (12-4pm)", "evening": "evening (4-8pm)"},
    "hinglish": {"morning": "subah (9-12 baje)", "afternoon": "dopahar (12-4 baje)", "evening": "shaam (4-8 baje)"},
    "hi": {"morning": "सुबह (9-12 बजे)", "afternoon": "दोपहर (12-4 बजे)", "evening": "शाम (4-8 बजे)"},
    "ta": {"morning": "காலை (9-12 மணி)", "afternoon": "மதியம் (12-4 மணி)", "evening": "மாலை (4-8 மணி)"},
}


def fmt_date(d: date, lang: str) -> str:
    lang = lang if lang in LANGS else "en"
    return f"{_WEEKDAYS[lang][d.weekday()]}, {d.day} {_MONTHS[lang][d.month - 1]}"


def fmt_slot(slot: str, lang: str) -> str:
    return SLOTS.get(lang, SLOTS["en"]).get(slot, slot)


T: dict[str, dict[str, str]] = {
    # ------------------------------------------------------------ openers
    "open.CUSTOMER_NOT_REACHABLE": {
        "en": "Hi {name}, this is {brand} delivery support. Our courier tried to deliver your order (AWB {awb}) but couldn't reach you. When should we try again? Tell us a day (today to {last_day}, no Sundays) and a time: morning, afternoon or evening.",
        "hinglish": "Namaste {name}, {brand} delivery support se baat kar rahe hain. Courier aapka order (AWB {awb}) deliver karne aaya tha par aapse baat nahi ho payi. Dobara kab aayein? Din bataiye (aaj se {last_day} tak, Sunday nahi) aur time: subah, dopahar ya shaam.",
        "hi": "नमस्ते {name}, हम {brand} डिलीवरी सपोर्ट से हैं। कूरियर आपका ऑर्डर (AWB {awb}) देने आया था, पर आपसे संपर्क नहीं हो पाया। हम दोबारा कब आएँ? कृपया दिन (आज से {last_day} तक, रविवार नहीं) और समय बताइए: सुबह, दोपहर या शाम।",
        "ta": "வணக்கம் {name}, இது {brand} டெலிவரி உதவி. உங்கள் ஆர்டரை (AWB {awb}) டெலிவரி செய்ய வந்தோம், ஆனால் உங்களைத் தொடர்பு கொள்ள முடியவில்லை. மீண்டும் எப்போது வரலாம்? ஒரு நாளையும் (இன்று முதல் {last_day} வரை, ஞாயிறு தவிர) நேரத்தையும் சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.",
    },
    "open.FUTURE_DELIVERY_REQUESTED": {
        "en": "Hi {name}, this is {brand} delivery support about your order (AWB {awb}). You asked us to come later. Which day suits you (today to {last_day}, no Sundays) and what time: morning, afternoon or evening?",
        "hinglish": "Namaste {name}, {brand} delivery support. Aapke order (AWB {awb}) ke liye aapne baad mein aane ko kaha tha. Kaunsa din theek rahega (aaj se {last_day} tak, Sunday nahi) aur kis time: subah, dopahar ya shaam?",
        "hi": "नमस्ते {name}, हम {brand} डिलीवरी सपोर्ट से हैं। आपके ऑर्डर (AWB {awb}) के लिए आपने बाद में आने को कहा था। कौन सा दिन ठीक रहेगा (आज से {last_day} तक, रविवार नहीं) और किस समय: सुबह, दोपहर या शाम?",
        "ta": "வணக்கம் {name}, இது {brand} டெலிவரி உதவி. உங்கள் ஆர்டருக்கு (AWB {awb}) பின்னர் வரச் சொன்னீர்கள். எந்த நாள் வசதி (இன்று முதல் {last_day} வரை, ஞாயிறு தவிர), எந்த நேரம்: காலை, மதியம் அல்லது மாலை?",
    },
    "open.ADDRESS_ISSUE": {
        "en": "Hi {name}, this is {brand} delivery support. Our courier couldn't find your address for order AWB {awb}. Please send your full address: house/flat number, street/area, a nearby landmark and the 6-digit pincode.",
        "hinglish": "Namaste {name}, {brand} delivery support. Courier ko aapke order (AWB {awb}) ka address nahi mila. Kripya poora address bhejiye: ghar/flat number, gali/area, paas ka landmark aur 6-digit pincode.",
        "hi": "नमस्ते {name}, हम {brand} डिलीवरी सपोर्ट से हैं। कूरियर को आपके ऑर्डर (AWB {awb}) का पता नहीं मिला। कृपया पूरा पता भेजिए: मकान/फ्लैट नंबर, गली/इलाका, पास का कोई लैंडमार्क और 6 अंकों का पिनकोड।",
        "ta": "வணக்கம் {name}, இது {brand} டெலிவரி உதவி. உங்கள் ஆர்டரின் (AWB {awb}) முகவரியை கூரியரால் கண்டுபிடிக்க முடியவில்லை. முழு முகவரியை அனுப்புங்கள்: வீடு/ஃப்ளாட் எண், தெரு/பகுதி, அருகிலுள்ள அடையாளம் (landmark) மற்றும் 6 இலக்க பின்கோடு.",
    },
    "open.COD_NOT_READY": {
        "en": "Hi {name}, this is {brand} delivery support. Our courier couldn't complete your cash-on-delivery order (AWB {awb}, ₹{amount}). You can pay online through a secure link, or tell us a day and time when the cash will be ready (today to {last_day}, no Sundays).",
        "hinglish": "Namaste {name}, {brand} delivery support. Aapka cash-on-delivery order (AWB {awb}, ₹{amount}) deliver nahi ho paya. Aap secure link se online pay kar sakte hain, ya bataiye kis din aur time cash ready hoga (aaj se {last_day} tak, Sunday nahi).",
        "hi": "नमस्ते {name}, हम {brand} डिलीवरी सपोर्ट से हैं। आपका कैश-ऑन-डिलीवरी ऑर्डर (AWB {awb}, ₹{amount}) डिलीवर नहीं हो पाया। आप सुरक्षित लिंक से ऑनलाइन भुगतान कर सकते हैं, या बताइए किस दिन और समय नकद तैयार होगा (आज से {last_day} तक, रविवार नहीं)।",
        "ta": "வணக்கம் {name}, இது {brand} டெலிவரி உதவி. உங்கள் கேஷ்-ஆன்-டெலிவரி ஆர்டரை (AWB {awb}, ₹{amount}) டெலிவரி செய்ய முடியவில்லை. பாதுகாப்பான லிங்க் மூலம் ஆன்லைனில் செலுத்தலாம், அல்லது பணம் எப்போது தயாராக இருக்கும் என்று நாள் மற்றும் நேரம் சொல்லுங்கள் (இன்று முதல் {last_day} வரை, ஞாயிறு தவிர).",
    },
    "open.CUSTOMER_REFUSED": {
        "en": "Hi {name}, this is {brand} delivery support. Our courier noted that your order (AWB {awb}) was not accepted. Do you still want it? If yes, tell us a day (today to {last_day}, no Sundays) and a time: morning, afternoon or evening. If not, just tell us and we'll return it.",
        "hinglish": "Namaste {name}, {brand} delivery support. Courier ke hisaab se aapka order (AWB {awb}) liya nahi gaya. Kya aapko abhi bhi chahiye? Haan toh din (aaj se {last_day} tak, Sunday nahi) aur time bataiye: subah, dopahar ya shaam. Nahi chahiye toh bata dijiye, hum wapas bhej denge.",
        "hi": "नमस्ते {name}, हम {brand} डिलीवरी सपोर्ट से हैं। कूरियर के अनुसार आपका ऑर्डर (AWB {awb}) लिया नहीं गया। क्या आपको अब भी चाहिए? हाँ तो दिन (आज से {last_day} तक, रविवार नहीं) और समय बताइए: सुबह, दोपहर या शाम। नहीं चाहिए तो बता दीजिए, हम वापस भेज देंगे।",
        "ta": "வணக்கம் {name}, இது {brand} டெலிவரி உதவி. உங்கள் ஆர்டர் (AWB {awb}) பெறப்படவில்லை என்று கூரியர் குறிப்பிட்டுள்ளார். இன்னும் வேண்டுமா? வேண்டுமென்றால் நாள் (இன்று முதல் {last_day} வரை, ஞாயிறு தவிர) மற்றும் நேரம் சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை. வேண்டாமென்றால் சொல்லுங்கள், திருப்பி அனுப்புகிறோம்.",
    },
    "open.footer": {
        "en": "(Reply in English, Hindi, Hinglish or Tamil. Reply STOP to stop messages.)",
        "hinglish": "(Messages band karne ke liye STOP likhiye.)",
        "hi": "(संदेश बंद करने के लिए STOP लिखें।)",
        "ta": "(செய்திகளை நிறுத்த STOP என அனுப்பவும்.)",
    },
    # ------------------------------------------------------------ re-attempt
    "ask.day_and_slot": {
        "en": "Sure. Which day (today to {last_day}, no Sundays) and what time: morning, afternoon or evening?",
        "hinglish": "Zaroor. Kaunsa din (aaj se {last_day} tak, Sunday nahi) aur kya time: subah, dopahar ya shaam?",
        "hi": "ज़रूर। कौन सा दिन (आज से {last_day} तक, रविवार नहीं) और क्या समय: सुबह, दोपहर या शाम?",
        "ta": "சரி. எந்த நாள் (இன்று முதல் {last_day} வரை, ஞாயிறு தவிர), எந்த நேரம்: காலை, மதியம் அல்லது மாலை?",
    },
    "ask.slot": {
        "en": "Got it, {date}. What time suits you: morning (9am-12pm), afternoon (12-4pm) or evening (4-8pm)?",
        "hinglish": "Theek hai, {date}. Kaunsa time: subah (9-12), dopahar (12-4) ya shaam (4-8)?",
        "hi": "ठीक है, {date}। कौन सा समय: सुबह (9-12), दोपहर (12-4) या शाम (4-8)?",
        "ta": "சரி, {date}. எந்த நேரம்: காலை (9-12), மதியம் (12-4) அல்லது மாலை (4-8)?",
    },
    "ask.day": {
        "en": "Got it, {slot}. Which day: today to {last_day} (no Sundays)?",
        "hinglish": "Theek hai, {slot}. Kaunsa din: aaj se {last_day} tak (Sunday nahi)?",
        "hi": "ठीक है, {slot}। कौन सा दिन: आज से {last_day} तक (रविवार नहीं)?",
        "ta": "சரி, {slot}. எந்த நாள்: இன்று முதல் {last_day} வரை (ஞாயிறு தவிர)?",
    },
    "err.sunday": {
        "en": "Sorry, we don't deliver on Sundays. Would {suggest} work instead?",
        "hinglish": "Maaf kijiye, Sunday ko delivery nahi hoti. Kya {suggest} chalega?",
        "hi": "क्षमा करें, रविवार को डिलीवरी नहीं होती। क्या {suggest} ठीक रहेगा?",
        "ta": "மன்னிக்கவும், ஞாயிற்றுக்கிழமை டெலிவரி இல்லை. {suggest} சரியாக இருக்குமா?",
    },
    "err.too_far": {
        "en": "We can re-attempt only between today and {last_day} (no Sundays). Please pick a day in that window.",
        "hinglish": "Hum sirf aaj se {last_day} tak dobara aa sakte hain (Sunday nahi). Is beech ka koi din bataiye.",
        "hi": "हम सिर्फ़ आज से {last_day} तक दोबारा आ सकते हैं (रविवार नहीं)। कृपया इसी बीच का कोई दिन बताइए।",
        "ta": "இன்று முதல் {last_day} வரை மட்டுமே மீண்டும் வர முடியும் (ஞாயிறு தவிர). அதற்குள் ஒரு நாளைத் தேர்ந்தெடுங்கள்.",
    },
    "err.past": {
        "en": "That date has already passed. Please pick a day between today and {last_day} (no Sundays).",
        "hinglish": "Woh din nikal gaya hai. Aaj se {last_day} tak ka koi din bataiye (Sunday nahi).",
        "hi": "वह तारीख़ निकल चुकी है। कृपया आज से {last_day} तक का कोई दिन बताइए (रविवार नहीं)।",
        "ta": "அந்த நாள் கடந்துவிட்டது. இன்று முதல் {last_day} வரை ஒரு நாளைச் சொல்லுங்கள் (ஞாயிறு தவிர).",
    },
    "err.slot_passed": {
        "en": "Today's {slot} slot is already over. Would {suggest} work?",
        "hinglish": "Aaj ka {slot} slot nikal gaya hai. Kya {suggest} chalega?",
        "hi": "आज का {slot} स्लॉट निकल चुका है। क्या {suggest} ठीक रहेगा?",
        "ta": "இன்றைய {slot} நேரம் முடிந்துவிட்டது. {suggest} சரியாக இருக்குமா?",
    },
    "confirm.reattempt": {
        "en": "To confirm: we'll re-attempt delivery on {date}, {slot}. Reply YES to confirm, or tell me what to change.",
        "hinglish": "Confirm kar dijiye: hum {date}, {slot} dobara delivery karenge. Sahi hai toh 'Haan' likhiye, warna bataiye kya badalna hai.",
        "hi": "पुष्टि करें: हम {date}, {slot} दोबारा डिलीवरी करेंगे। सही है तो 'हाँ' लिखें, वरना बताइए क्या बदलना है।",
        "ta": "உறுதிப்படுத்தவும்: {date}, {slot} மீண்டும் டெலிவரி செய்வோம். சரி என்றால் 'ஆம்' என்று பதில் அனுப்புங்கள், இல்லையெனில் என்ன மாற்ற வேண்டும் என்று சொல்லுங்கள்.",
    },
    "done.reattempt": {
        "en": "Done ✅ Your delivery is re-scheduled for {date}, {slot}. {cod_note}Please keep your phone reachable. Thank you!",
        "hinglish": "Ho gaya ✅ Aapki delivery {date}, {slot} ke liye schedule ho gayi hai. {cod_note}Kripya phone on rakhiye. Dhanyavaad!",
        "hi": "हो गया ✅ आपकी डिलीवरी {date}, {slot} के लिए तय हो गई है। {cod_note}कृपया फ़ोन चालू रखें। धन्यवाद!",
        "ta": "முடிந்தது ✅ உங்கள் டெலிவரி {date}, {slot} க்கு மாற்றப்பட்டது. {cod_note}தயவுசெய்து ஃபோனை ஆன் செய்து வைத்திருங்கள். நன்றி!",
    },
    "cod_note": {
        "en": "Please keep ₹{amount} ready. ",
        "hinglish": "₹{amount} cash ready rakhiye. ",
        "hi": "₹{amount} नकद तैयार रखें। ",
        "ta": "₹{amount} பணத்தை தயாராக வைத்திருங்கள். ",
    },
    # ------------------------------------------------------------ address
    "ask.address": {
        "en": "Please send your full address: house/flat number, street/area, a nearby landmark and the 6-digit pincode.",
        "hinglish": "Kripya poora address bhejiye: ghar/flat number, gali/area, paas ka landmark aur 6-digit pincode.",
        "hi": "कृपया पूरा पता भेजिए: मकान/फ्लैट नंबर, गली/इलाका, पास का लैंडमार्क और 6 अंकों का पिनकोड।",
        "ta": "முழு முகவரியை அனுப்புங்கள்: வீடு/ஃப்ளாட் எண், தெரு/பகுதி, அருகிலுள்ள அடையாளம் மற்றும் 6 இலக்க பின்கோடு.",
    },
    "ask.house": {
        "en": "Thanks. What is the house/flat number and street/area?",
        "hinglish": "Shukriya. Ghar/flat number aur gali/area kya hai?",
        "hi": "धन्यवाद। मकान/फ्लैट नंबर और गली/इलाका क्या है?",
        "ta": "நன்றி. வீடு/ஃப்ளாட் எண் மற்றும் தெரு/பகுதி என்ன?",
    },
    "ask.landmark": {
        "en": "Thanks. Is there a landmark near you (shop, temple, ATM, school)? It helps the courier find you.",
        "hinglish": "Shukriya. Paas mein koi landmark hai (dukaan, mandir, ATM, school)? Courier ko dhoondhne mein madad milegi.",
        "hi": "धन्यवाद। पास में कोई लैंडमार्क है (दुकान, मंदिर, ATM, स्कूल)? इससे कूरियर को ढूँढने में मदद मिलेगी।",
        "ta": "நன்றி. அருகில் ஏதாவது அடையாளம் (கடை, கோயில், ATM, பள்ளி) உள்ளதா? கூரியர் கண்டுபிடிக்க உதவும்.",
    },
    "ask.pincode": {
        "en": "Thanks. What is the 6-digit pincode?",
        "hinglish": "Shukriya. 6-digit pincode kya hai?",
        "hi": "धन्यवाद। 6 अंकों का पिनकोड क्या है?",
        "ta": "நன்றி. 6 இலக்க பின்கோடு என்ன?",
    },
    "err.bad_pincode": {
        "en": "{pin} doesn't look like a valid pincode. Could you check and send the correct 6-digit pincode?",
        "hinglish": "{pin} sahi pincode nahi lag raha. Kripya check karke sahi 6-digit pincode bhejiye.",
        "hi": "{pin} सही पिनकोड नहीं लग रहा। कृपया जाँचकर सही 6 अंकों का पिनकोड भेजिए।",
        "ta": "{pin} சரியான பின்கோடாகத் தெரியவில்லை. சரிபார்த்து சரியான 6 இலக்க பின்கோடை அனுப்புங்கள்.",
    },
    "err.unserviceable": {
        "en": "Sorry, we don't deliver to pincode {pin}. Could you double-check the pincode?",
        "hinglish": "Maaf kijiye, pincode {pin} par hum deliver nahi karte. Kripya pincode dobara check kijiye.",
        "hi": "क्षमा करें, पिनकोड {pin} पर हम डिलीवरी नहीं करते। कृपया पिनकोड दोबारा जाँचें।",
        "ta": "மன்னிக்கவும், பின்கோடு {pin} க்கு டெலிவரி இல்லை. பின்கோடை மீண்டும் சரிபார்க்க முடியுமா?",
    },
    "confirm.address": {
        "en": "To confirm, the new address is: {line1}, Landmark: {landmark}, {city} - {pincode}. Reply YES to confirm, or tell me what to change.",
        "hinglish": "Confirm kar dijiye, naya address: {line1}, Landmark: {landmark}, {city} - {pincode}. Sahi hai toh 'Haan' likhiye, warna bataiye kya badalna hai.",
        "hi": "पुष्टि करें, नया पता: {line1}, लैंडमार्क: {landmark}, {city} - {pincode}। सही है तो 'हाँ' लिखें, वरना बताइए क्या बदलना है।",
        "ta": "உறுதிப்படுத்தவும், புதிய முகவரி: {line1}, அடையாளம்: {landmark}, {city} - {pincode}. சரி என்றால் 'ஆம்' என்று பதில் அனுப்புங்கள், இல்லையெனில் என்ன மாற்ற வேண்டும் என்று சொல்லுங்கள்.",
    },
    "done.address": {
        "en": "Done ✅ Your address is updated. The courier will use it on the next delivery attempt. Thank you!",
        "hinglish": "Ho gaya ✅ Aapka address update ho gaya hai. Agli delivery mein courier isi address par aayega. Dhanyavaad!",
        "hi": "हो गया ✅ आपका पता अपडेट हो गया है। अगली डिलीवरी में कूरियर इसी पते पर आएगा। धन्यवाद!",
        "ta": "முடிந்தது ✅ உங்கள் முகவரி புதுப்பிக்கப்பட்டது. அடுத்த டெலிவரியில் கூரியர் இந்த முகவரிக்கு வருவார். நன்றி!",
    },
    # ------------------------------------------------------------ prepaid
    "confirm.prepaid": {
        "en": "To confirm: switch this order (₹{amount}) to online payment? We'll send you a secure payment link. Reply YES to confirm.",
        "hinglish": "Confirm kar dijiye: is order (₹{amount}) ko online payment mein badal dein? Hum aapko secure payment link bhejenge. Sahi hai toh 'Haan' likhiye.",
        "hi": "पुष्टि करें: क्या इस ऑर्डर (₹{amount}) को ऑनलाइन भुगतान में बदल दें? हम आपको सुरक्षित भुगतान लिंक भेजेंगे। सही है तो 'हाँ' लिखें।",
        "ta": "உறுதிப்படுத்தவும்: இந்த ஆர்டரை (₹{amount}) ஆன்லைன் கட்டணமாக மாற்றலாமா? பாதுகாப்பான கட்டண லிங்கை அனுப்புவோம். சரி என்றால் 'ஆம்' என்று பதில் அனுப்புங்கள்.",
    },
    "done.prepaid": {
        "en": "Done ✅ Your order is switched to online payment. Pay securely here: {link}. Once paid, the courier delivers with no cash needed.",
        "hinglish": "Ho gaya ✅ Aapka order online payment par badal gaya hai. Yahan secure payment kijiye: {link}. Payment ke baad courier bina cash ke deliver karega.",
        "hi": "हो गया ✅ आपका ऑर्डर ऑनलाइन भुगतान में बदल गया है। यहाँ सुरक्षित भुगतान करें: {link}। भुगतान के बाद कूरियर बिना नकद के डिलीवरी करेगा।",
        "ta": "முடிந்தது ✅ உங்கள் ஆர்டர் ஆன்லைன் கட்டணமாக மாற்றப்பட்டது. இங்கே பாதுகாப்பாக செலுத்துங்கள்: {link}. செலுத்திய பின் பணம் இல்லாமல் கூரியர் டெலிவரி செய்வார்.",
    },
    # ------------------------------------------------------------ RTO
    "confirm.rto": {
        "en": "Understood. Sometimes a family member places the order. To confirm: you don't want this order and we should return it to {brand}? Reply YES to confirm, or tell us a day and time if you'd like it delivered after all.",
        "hinglish": "Samajh gaye. Kabhi-kabhi ghar ka koi aur order kar deta hai. Confirm kar dijiye: aapko yeh order nahi chahiye aur hum ise {brand} ko wapas bhej dein? Sahi hai toh 'Haan' likhiye, ya agar chahiye toh din aur time bataiye.",
        "hi": "समझ गए। कभी-कभी परिवार का कोई और सदस्य ऑर्डर कर देता है। पुष्टि करें: आपको यह ऑर्डर नहीं चाहिए और हम इसे {brand} को वापस भेज दें? सही है तो 'हाँ' लिखें, या अगर चाहिए तो दिन और समय बताइए।",
        "ta": "புரிந்தது. சில நேரம் குடும்பத்தில் வேறு யாராவது ஆர்டர் செய்திருக்கலாம். உறுதிப்படுத்தவும்: இந்த ஆர்டர் வேண்டாம், {brand} க்கு திருப்பி அனுப்பலாமா? சரி என்றால் 'ஆம்' என்று பதில் அனுப்புங்கள், அல்லது வேண்டுமென்றால் நாள் மற்றும் நேரம் சொல்லுங்கள்.",
    },
    "done.rto": {
        "en": "Done. This order will be returned to {brand}. You don't need to do anything else. Thank you for letting us know.",
        "hinglish": "Ho gaya. Yeh order {brand} ko wapas bhej diya jayega. Aapko kuch aur karne ki zarurat nahi. Batane ke liye shukriya.",
        "hi": "हो गया। यह ऑर्डर {brand} को वापस भेज दिया जाएगा। आपको और कुछ करने की ज़रूरत नहीं है। बताने के लिए धन्यवाद।",
        "ta": "முடிந்தது. இந்த ஆர்டர் {brand} க்கு திருப்பி அனுப்பப்படும். நீங்கள் வேறு எதுவும் செய்ய வேண்டியதில்லை. தெரிவித்ததற்கு நன்றி.",
    },
    # ------------------------------------------------------------ guardrails
    "no_promise": {
        "en": "I'm sorry, I can't change the price or add anything extra to this order. What I can do: arrange a new delivery attempt at a time that suits you, or return the order to {brand}. Which would you prefer?",
        "hinglish": "Maaf kijiye, is order ki keemat mein koi badlav ya extra kuch nahi ho sakta. Main yeh kar sakta hoon: aapke time par dobara delivery, ya order {brand} ko wapas. Aap kya chahenge?",
        "hi": "क्षमा करें, इस ऑर्डर की कीमत में कोई बदलाव या अतिरिक्त कुछ नहीं हो सकता। मैं यह कर सकता हूँ: आपके समय पर दोबारा डिलीवरी, या ऑर्डर {brand} को वापस। आप क्या चाहेंगे?",
        "ta": "மன்னிக்கவும், இந்த ஆர்டரின் விலையை மாற்றவோ கூடுதலாக எதுவும் தரவோ இயலாது. நான் செய்யக்கூடியது: உங்களுக்கு வசதியான நேரத்தில் மீண்டும் டெலிவரி, அல்லது ஆர்டரை {brand} க்கு திருப்பி அனுப்புதல். எதை விரும்புகிறீர்கள்?",
    },
    "redirect": {
        "en": "I can only help with your {brand} delivery (AWB {awb}) here. {question}",
        "hinglish": "Main yahan sirf aapki {brand} delivery (AWB {awb}) mein madad kar sakta hoon. {question}",
        "hi": "मैं यहाँ सिर्फ़ आपकी {brand} डिलीवरी (AWB {awb}) में मदद कर सकता हूँ। {question}",
        "ta": "இங்கே உங்கள் {brand} டெலிவரிக்கு (AWB {awb}) மட்டுமே உதவ முடியும். {question}",
    },
    "q.slot": {
        "en": "When should we deliver? Tell us a day (today to {last_day}, no Sundays) and morning, afternoon or evening.",
        "hinglish": "Delivery kab karein? Din (aaj se {last_day} tak, Sunday nahi) aur subah, dopahar ya shaam bataiye.",
        "hi": "डिलीवरी कब करें? दिन (आज से {last_day} तक, रविवार नहीं) और सुबह, दोपहर या शाम बताइए।",
        "ta": "எப்போது டெலிவரி செய்யலாம்? நாள் (இன்று முதல் {last_day} வரை, ஞாயிறு தவிர) மற்றும் காலை, மதியம் அல்லது மாலை சொல்லுங்கள்.",
    },
    "q.address": {
        "en": "Please send your full address with house number, landmark and 6-digit pincode.",
        "hinglish": "Kripya ghar number, landmark aur 6-digit pincode ke saath poora address bhejiye.",
        "hi": "कृपया मकान नंबर, लैंडमार्क और 6 अंकों के पिनकोड के साथ पूरा पता भेजिए।",
        "ta": "வீட்டு எண், அடையாளம் மற்றும் 6 இலக்க பின்கோடுடன் முழு முகவரியை அனுப்புங்கள்.",
    },
    "q.cod": {
        "en": "Would you like to pay online through a secure link, or tell us when the cash will be ready?",
        "hinglish": "Kya aap secure link se online pay karna chahenge, ya bataiye cash kab ready hoga?",
        "hi": "क्या आप सुरक्षित लिंक से ऑनलाइन भुगतान करना चाहेंगे, या बताइए नकद कब तैयार होगा?",
        "ta": "பாதுகாப்பான லிங்க் மூலம் ஆன்லைனில் செலுத்த விரும்புகிறீர்களா, அல்லது பணம் எப்போது தயாராக இருக்கும் என்று சொல்கிறீர்களா?",
    },
    "q.refused": {
        "en": "Do you still want this order? Tell us a day and time, or tell us to return it.",
        "hinglish": "Kya aapko yeh order chahiye? Din aur time bataiye, ya wapas bhejne ko boliye.",
        "hi": "क्या आपको यह ऑर्डर चाहिए? दिन और समय बताइए, या वापस भेजने को कहिए।",
        "ta": "இந்த ஆர்டர் இன்னும் வேண்டுமா? நாள் மற்றும் நேரம் சொல்லுங்கள், அல்லது திருப்பி அனுப்பச் சொல்லுங்கள்.",
    },
    "abuse_close": {
        "en": "I'm sorry for the trouble. I'll stop here. If you need help with this delivery later, you can reach {ops_contact}. Thank you.",
        "hinglish": "Pareshani ke liye maafi chahte hain. Main yahin rukta hoon. Is delivery ke liye baad mein madad chahiye toh {ops_contact} par sampark karein. Dhanyavaad.",
        "hi": "असुविधा के लिए क्षमा चाहते हैं। मैं यहीं रुकता हूँ। इस डिलीवरी के लिए बाद में मदद चाहिए तो {ops_contact} पर संपर्क करें। धन्यवाद।",
        "ta": "சிரமத்திற்கு மன்னிக்கவும். இத்துடன் நிறுத்துகிறேன். இந்த டெலிவரிக்கு பின்னர் உதவி தேவைப்பட்டால் {ops_contact} ஐத் தொடர்பு கொள்ளுங்கள். நன்றி.",
    },
    "opt_out": {
        "en": "You're unsubscribed. We won't message you again. If you need help, you can reach {ops_contact}.",
        "hinglish": "Aapko unsubscribe kar diya gaya hai. Hum aapko dobara message nahi karenge. Madad ke liye {ops_contact} par sampark karein.",
        "hi": "आपको अनसब्सक्राइब कर दिया गया है। हम आपको दोबारा संदेश नहीं भेजेंगे। मदद के लिए {ops_contact} पर संपर्क करें।",
        "ta": "நீங்கள் குழுவிலகிவிட்டீர்கள். இனி உங்களுக்கு செய்தி அனுப்ப மாட்டோம். உதவிக்கு {ops_contact} ஐத் தொடர்பு கொள்ளுங்கள்.",
    },
    "reminder": {
        "en": "Reminder from {brand} delivery support: your order (AWB {awb}) is waiting. {question}",
        "hinglish": "{brand} delivery support se reminder: aapka order (AWB {awb}) intezaar kar raha hai. {question}",
        "hi": "{brand} डिलीवरी सपोर्ट से रिमाइंडर: आपका ऑर्डर (AWB {awb}) इंतज़ार कर रहा है। {question}",
        "ta": "{brand} டெலிவரி உதவியிலிருந்து நினைவூட்டல்: உங்கள் ஆர்டர் (AWB {awb}) காத்திருக்கிறது. {question}",
    },
    "handoff": {
        "en": "Sure, I'm passing this to our delivery team. Someone will get back to you shortly.",
        "hinglish": "Zaroor, main yeh hamari delivery team ko de raha hoon. Koi jaldi aapse sampark karega.",
        "hi": "ज़रूर, मैं यह हमारी डिलीवरी टीम को दे रहा हूँ। कोई जल्द ही आपसे संपर्क करेगा।",
        "ta": "சரி, இதை எங்கள் டெலிவரி குழுவிடம் ஒப்படைக்கிறேன். விரைவில் உங்களைத் தொடர்பு கொள்வார்கள்.",
    },
    "confirm.no": {
        "en": "No problem. Please tell me what you'd like to change.",
        "hinglish": "Koi baat nahi. Bataiye kya badalna hai.",
        "hi": "कोई बात नहीं। बताइए क्या बदलना है।",
        "ta": "பரவாயில்லை. என்ன மாற்ற வேண்டும் என்று சொல்லுங்கள்.",
    },
    "confirm.again": {
        "en": "Please reply YES to confirm, or tell me what to change.",
        "hinglish": "Confirm karne ke liye 'Haan' likhiye, ya bataiye kya badalna hai.",
        "hi": "पुष्टि के लिए 'हाँ' लिखें, या बताइए क्या बदलना है।",
        "ta": "உறுதிப்படுத்த 'ஆம்' என்று அனுப்புங்கள், அல்லது என்ன மாற்ற வேண்டும் என்று சொல்லுங்கள்.",
    },
    "already_done": {
        "en": "Your request is already recorded: {summary}. For any other change, our delivery team will help. Reply HELP to reach them.",
        "hinglish": "Aapki request pehle hi record ho chuki hai: {summary}. Kisi aur badlav ke liye hamari team madad karegi. HELP likhiye.",
        "hi": "आपका अनुरोध पहले ही दर्ज हो चुका है: {summary}। किसी और बदलाव के लिए हमारी टीम मदद करेगी। HELP लिखें।",
        "ta": "உங்கள் கோரிக்கை ஏற்கனவே பதிவு செய்யப்பட்டுள்ளது: {summary}. வேறு மாற்றத்திற்கு எங்கள் குழு உதவும். HELP என அனுப்புங்கள்.",
    },
    "writeback_pending": {
        "en": "Thank you, noted. We're confirming this with the courier system and will update you shortly.",
        "hinglish": "Shukriya, note kar liya. Hum courier system se confirm kar rahe hain, jaldi update denge.",
        "hi": "धन्यवाद, नोट कर लिया। हम कूरियर सिस्टम से पुष्टि कर रहे हैं, जल्द अपडेट देंगे।",
        "ta": "நன்றி, குறித்துக்கொண்டோம். கூரியர் அமைப்புடன் உறுதிசெய்து விரைவில் தெரிவிப்போம்.",
    },
    "not_allowed": {
        "en": "Thanks. I'll pass this request to our delivery team; they'll get back to you shortly.",
        "hinglish": "Shukriya. Main yeh request hamari delivery team ko de raha hoon, woh jaldi sampark karenge.",
        "hi": "धन्यवाद। मैं यह अनुरोध हमारी डिलीवरी टीम को दे रहा हूँ, वे जल्द संपर्क करेंगे।",
        "ta": "நன்றி. இந்தக் கோரிக்கையை எங்கள் டெலிவரி குழுவிடம் அனுப்புகிறேன், விரைவில் தொடர்பு கொள்வார்கள்.",
    },
    "summary.reattempt": {"en": "delivery on {date}, {slot}", "hinglish": "delivery {date}, {slot}", "hi": "डिलीवरी {date}, {slot}", "ta": "டெலிவரி {date}, {slot}"},
    "summary.address": {"en": "address updated to {line1}, {pincode}", "hinglish": "address update: {line1}, {pincode}", "hi": "पता अपडेट: {line1}, {pincode}", "ta": "முகவரி புதுப்பிப்பு: {line1}, {pincode}"},
    "summary.prepaid": {"en": "switched to online payment", "hinglish": "online payment par badla gaya", "hi": "ऑनलाइन भुगतान में बदला गया", "ta": "ஆன்லைன் கட்டணமாக மாற்றப்பட்டது"},
    "summary.rto": {"en": "order to be returned", "hinglish": "order wapas bheja jayega", "hi": "ऑर्डर वापस भेजा जाएगा", "ta": "ஆர்டர் திருப்பி அனுப்பப்படும்"},
    "none": {"en": "none", "hinglish": "nahi", "hi": "कोई नहीं", "ta": "இல்லை"},
}

_EMOJI = re.compile("\\s?[\u2600-\u27BF\U0001F300-\U0001FAFF]\uFE0F?")


def t(key: str, lang: str, tone: str = "friendly", **kw) -> str:
    lang = lang if lang in LANGS else "en"
    msg = T[key].get(lang) or T[key]["en"]
    out = msg.format(**kw)
    if tone == "formal":
        stop = "।" if lang == "hi" else "."
        out = _EMOJI.sub(stop, out).replace(stop + stop, stop).replace("!" + stop, "!")
    return out
