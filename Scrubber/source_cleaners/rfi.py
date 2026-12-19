"""只删除可确认的订阅和分享区块，保留其后段落。"""
import re


def clean(text: str) -> str:
    return re.sub(
        r"(?m)^\*\*Newsletter\*\* Recevez toute l'actualité internationale directement dans votre\s+"
        r"boite mail\n\n\[Je m'abonne\]\(https://emailing\.rfi\.fr/fr/subscribe\)\n\n"
        r"Suivez toute l'actualité internationale en téléchargeant l'application RFI\n\n"
        r"\[\]\(\) \[\]\(\)\n\nPartager :\n\n"
        r"(?: +\* \[ \]\((?:https://|whatsapp:|mailto:)[^\n]*(?:\n[^\n]+)*)(?=\n\n|\Z)",
        "", text)
