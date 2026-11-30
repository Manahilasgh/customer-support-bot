"""
Greetings, thanks and goodbyes get a friendly canned reply: no search, no model call, and they are not
logged as "unanswered questions". Only a message that is ENTIRELY small talk counts, so
"hi, what is the refund policy?" still goes through the normal pipeline.
"""
import re

_GREETINGS = {
    "hi", "hii", "hiii", "hello", "hellooo", "hey", "heya", "hiya", "howdy", "yo", "hola", "namaste", "greetings",
    "salam", "assalam o alaikum", "assalamualaikum", "assalam alaikum", "as salaam alaikum",
    "good morning", "good afternoon", "good evening", "hi there", "hello there", "hey there",
    "hi bot", "hello bot", "hey bot", "whats up", "sup",
}
_THANKS = {
    "thanks", "thank you", "thx", "ty", "thank u", "thanks a lot", "thank you so much", "thanks so much",
    "thank you very much", "much appreciated", "cheers", "thanks bot", "thank you bot",
}
_BYE = {"bye", "goodbye", "bye bye", "see you", "see ya", "cya", "good night", "take care", "have a nice day"}
_ACK = {"ok", "okay", "k", "cool", "great", "nice", "got it", "alright", "sure", "perfect", "awesome", "understood"}
_HOW_ARE_YOU = {"how are you", "how are you doing", "hows it going", "how do you do", "how r u"}

_REPLIES = (
    (_GREETINGS, "Hi! How can I help you today?"),
    (_THANKS, "You're welcome! Is there anything else I can help with?"),
    (_BYE, "Goodbye! Come back any time."),
    (_ACK, "Let me know if you have another question."),
    (_HOW_ARE_YOU, "I'm doing well, thanks for asking! What can I help you with?"),
)


def smalltalk_reply(text: str) -> str | None:
    cleaned = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", text.lower().replace("'", ""))).strip()
    if not cleaned or len(cleaned) > 40:
        return None
    for phrases, reply in _REPLIES:
        if cleaned in phrases:
            return reply
    return None