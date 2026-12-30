"""Conservative, scoring-only cleanup for plain-text job descriptions."""
import re

# Collectors often flatten HTML into one line. Match whole sentences only.
_BOUNDARY = re.compile(r"(?<=[.!?])\s+|[\r\n]+")
_BOILERPLATE = re.compile(
    r"(?:[\W_]*check out our (?:tech blog|about .{1,100}pages?,? as well as .{1,100}for more info)"
    r"|(?:for more information, visit www\.\S+ and )?follow us on (?:twitter|linkedin|instagram|facebook|youtube).{0,100}"
    r"|we celebrate diversity and are committed to creating an inclusive environment for all employees"
    r"|we believe in equality of opportunity and welcome candidates from all backgrounds regardless of .+"
    r"|equal opportunity we welcome applications from everybody, regardless of .+"
    r"|(?:we (?:do not|will not) discriminate|we consider all qualified applicants) "
    r"(?:on the basis of|without regard to|based on) .+"
    r"|(?:[\w &’'.,-]{1,60} (?:is|are)(?: proud to be)? an? )?equal (?:employment )?opportunity employer"
    r"(?: and (?:does|do) not discriminate (?:on the basis of|based on) .+)?"
    r"|(?:privacy )?[\w &’-]{1,40} will process your personal information in accordance with our candidate privacy policy"
    r'|by clicking "submit application,?" you acknowledge that you have read [\w &’\x27-]{1,50} '
    r"candidate privacy notice and consent to the use of your personal information as described"
    r"|to find out how we use and protect your personal data during the hiring process, please see our candidate privacy notice"
    r"|we care about having a diversity of experiences, profiles and backgrounds in our team"
    r"|(?:please )?(?:read|review|see) our (?:candidate |applicant )?privacy (?:policy|notice))"
    r"\s*[.!]?", re.I)
# Retain mixed sentences, including location tags, pay and eligibility exceptions.
_PROTECTED = re.compile(
    r"[#$€£¥\d;:]|\b(?:must|required?|requires|requirements?|minimum|experience|skills?|"
    r"degree|years?|visa|sponsor\w*|authori[sz]\w*|eligible|eligibility|clearance|"
    r"remote|hybrid|onsite|on-site|office|location|relocat\w*|salary|pay|compensation|"
    r"benefits?|equity|bonus|hours?|travel|except|unless|however|but|only|apply|"
    r"deadline|responsibilities|qualifications?|accommodations?)\b", re.I)


def clean_description(description):
    if not description:
        return description
    kept = []
    for part in _BOUNDARY.split(description.replace("&nbsp;", " ")):
        sentence = " ".join(part.split())
        if not sentence:
            continue
        if kept and sentence == kept[-1] and len(sentence) >= 40:
            continue
        if (len(sentence) <= 800 and not _PROTECTED.search(sentence)
                and _BOILERPLATE.fullmatch(sentence)):
            continue
        kept.append(sentence)
    return " ".join(kept) or description
