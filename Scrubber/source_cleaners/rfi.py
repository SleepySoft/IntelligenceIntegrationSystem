"""清理模式：只删除连续出现的订阅、应用推广和分享链接组件，保留后续段落。"""
import re


def clean(text: str) -> str:
    return re.sub(
        r"(?m)^\*\*Newsletter\*\* Recevez toute l'actualité internationale directement dans votre\s+"
        r"boite mail\n\n\[Je m'abonne\]\(https://emailing\.rfi\.fr/fr/subscribe\)\n\n"
        r"Suivez toute l'actualité internationale en téléchargeant l'application RFI\n\n"
        r"\[\]\(\) \[\]\(\)\n\nPartager :\n\n"
        r"(?: +\* \[ \]\((?:https://|whatsapp:|mailto:)[^\n]*(?:\n[^\n]+)*)(?=\n\n|\Z)",
        "", text)
