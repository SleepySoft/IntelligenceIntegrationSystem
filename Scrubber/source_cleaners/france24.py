"""清理模式：完整匹配隐私横幅、嵌入媒体授权及浏览器扩展提示，移除空的文末关键词标题。

按整段检查界面文案。保留视频标题、来源、关键词内容及提及 cookies 的新闻。
"""
import re

_PRIVACY = (
    'Vos données personnelles, vos choix, notre responsabilité\n'
    '\n'
    'Nous et nos partenaires utilisons des cookies ou technologies similaires pour accéder et '
    'stocker des informations non sensibles telles que votre adresse IP.\n'
    '\n'
    'Le traitement de vos données personnelles nous permet par exemple l’amélioration de votre '
    'expérience utilisateur, la mesure d’audience du site, les fonctionnalités de réseaux '
    "sociaux, ou l'affichage de publicités personnalisées.\n"
    '\n'
    'En cliquant sur "Accepter", vous consentez au dépôt de cookies ou technologies similaires '
    'par France Médias Monde et ses partenaires.\n'
    '\n'
    'Vous pouvez à tout moment modifier vos choix ou retirer votre consentement en cliquant sur'
    ' "Paramétrer" ci-dessous ou depuis le lien "Gérer mes consentements" présent dans le menu.'
    '\n'
    '\n'
    'Avec nos partenaires, nous traitons les données pour les finalités suivantes, en nous '
    'basant sur votre consentement :\n'
    '\n'
    'stocker et/ou accéder à des informations sur un terminal, publicités et contenu '
    'personnalisés, mesure de performance des publicités et du contenu, études d’audience et '
    'développement de services'
)
_EXTENSION = ("Une extension de votre navigateur semble bloquer le chargement du lecteur vidéo. "
              "Pour pouvoir regarder ce contenu, vous devez la désactiver ou la désinstaller.")
_CONSENT = re.compile(
    r"Pour afficher ce contenu (?:YouTube|Instagram|X \(Twitter\)|Facebook)?, "
    r"il est nécessaire d'autoriser les cookies de mesure d'audience et de publicité\."
)


def clean(text: str) -> str:
    text = text.removeprefix(_PRIVACY + "\n\n")
    text = "\n\n".join(p for p in text.split("\n\n")
                       if p.strip() != _EXTENSION and not _CONSENT.fullmatch(p.strip()))
    return re.sub(r"\n+Mots-clés associés à (?:l’article|la vidéo)\s*\Z", "", text)
