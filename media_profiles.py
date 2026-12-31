from functools import lru_cache

# Optional profiles for authorized, single-video requests. CDN and API hosts
# are usable by the worker, but are not accepted as user-submitted URLs unless
# separately approved by the administrator. Never allow all Google/Meta hosts.
PLATFORM_HOSTS = {
    'youtube': (
        ('youtube.com','www.youtube.com','m.youtube.com','youtu.be','www.youtu.be'),
        ('youtubei.googleapis.com','www.youtube-nocookie.com','googlevideo.com','*.googlevideo.com','ytimg.com','*.ytimg.com'),
    ),
    'instagram': (
        ('instagram.com','www.instagram.com','m.instagram.com','instagr.am','www.instagr.am'),
        ('cdninstagram.com','*.cdninstagram.com','fbcdn.net','*.fbcdn.net'),
    ),
    'facebook': (
        ('facebook.com','www.facebook.com','m.facebook.com','mbasic.facebook.com','web.facebook.com','fb.watch','www.fb.watch'),
        ('graph.facebook.com','fbcdn.net','*.fbcdn.net'),
    ),
    'tiktok': (
        ('tiktok.com','www.tiktok.com','m.tiktok.com','vm.tiktok.com','vt.tiktok.com'),
        ('v19-webapp-prime.tiktok.com','tiktokv.com','*.tiktokv.com','tiktokv.us','*.tiktokv.us',
         'tiktokcdn.com','*.tiktokcdn.com','tiktokcdn-us.com','*.tiktokcdn-us.com',
         'tiktokcdn-eu.com','*.tiktokcdn-eu.com'),
    ),
    'twitter': (
        ('x.com','www.x.com','twitter.com','www.twitter.com','mobile.twitter.com','m.twitter.com','t.co'),
        ('api.twitter.com','api.x.com','syndication.twitter.com','twimg.com','*.twimg.com'),
    ),
    'vimeo': (
        ('vimeo.com','www.vimeo.com','player.vimeo.com'),
        ('api.vimeo.com','vimeocdn.com','*.vimeocdn.com','vod-progressive.akamaized.net','vod-adaptive.akamaized.net'),
    ),
    'dailymotion': (
        ('dailymotion.com','www.dailymotion.com','geo.dailymotion.com','dai.ly','www.dai.ly'),
        ('api.dailymotion.com','graphql.api.dailymotion.com','dmcdn.net','*.dmcdn.net'),
    ),
    'reddit': (
        ('reddit.com','www.reddit.com','old.reddit.com','redd.it','v.redd.it'),
        ('i.redd.it','redditmedia.com','*.redditmedia.com','redditstatic.com','*.redditstatic.com'),
    ),
    'pinterest': (
        ('pinterest.com','www.pinterest.com','pin.it','www.pin.it'),
        ('api.pinterest.com','pinimg.com','*.pinimg.com'),
    ),
    'twitch': (
        ('twitch.tv','www.twitch.tv','m.twitch.tv','clips.twitch.tv','player.twitch.tv'),
        ('api.twitch.tv','gql.twitch.tv','ttvnw.net','*.ttvnw.net','jtvnw.net','*.jtvnw.net','twitchcdn.net','*.twitchcdn.net'),
    ),
    'snapchat': (
        ('snapchat.com','www.snapchat.com','story.snapchat.com','t.snapchat.com'),
        ('sc-cdn.net','*.sc-cdn.net','snapchatcdn.com','*.snapchatcdn.com'),
    ),
    'rumble': (
        ('rumble.com','www.rumble.com'),
        ('rmbl.ws','*.rmbl.ws','rumble.cloud','*.rumble.cloud','1a-1791.com','*.1a-1791.com'),
    ),
    'bilibili': (
        ('bilibili.com','www.bilibili.com','m.bilibili.com','player.bilibili.com','b23.tv','bilibili.tv','www.bilibili.tv'),
        ('api.bilibili.com','api.bilibili.tv','bilivideo.com','*.bilivideo.com','bilivideo.cn','*.bilivideo.cn','hdslb.com','*.hdslb.com','bstarstatic.com','*.bstarstatic.com'),
    ),
    'bluesky': (
        ('bsky.app','www.bsky.app'),
        ('public.api.bsky.app','video.bsky.app','cdn.bsky.app'),
    ),
    'linkedin': (
        ('linkedin.com','www.linkedin.com','lnkd.in','www.lnkd.in'),
        ('licdn.com','*.licdn.com'),
    ),
    'telegram': (
        ('t.me','www.t.me','telegram.me'),
        ('telegram.org','*.telegram.org','telegram-cdn.org','*.telegram-cdn.org'),
    ),
    'vk': (
        ('vk.com','www.vk.com','m.vk.com','vk.ru','vkvideo.ru','www.vkvideo.ru'),
        ('vkuser.net','*.vkuser.net','vkcdn.ru','*.vkcdn.ru','userapi.com','*.userapi.com'),
    ),
}

def platform_selection(value):
    names = tuple(dict.fromkeys(p.strip().lower() for p in value.split(',') if p.strip()))
    return tuple(PLATFORM_HOSTS) if names == ('all',) else names

@lru_cache(maxsize=8)
def host_rules(custom, platforms, entry):
    """Compile configuration only. DNS and private IP checks still run for every connection."""
    rules = set(custom)
    for platform in platforms:
        pages, services = PLATFORM_HOSTS.get(platform, ((), ()))
        rules.update(pages)
        if not entry:
            rules.update(services)
    exact = frozenset(rule for rule in rules if not rule.startswith('*.'))
    suffixes = tuple(rule[1:] for rule in rules if rule.startswith('*.'))
    return exact, suffixes


def host_matches(host, custom, platforms=(), entry=False):
    name = str(host or '').lower().rstrip('.')
    exact, suffixes = host_rules(custom, platforms, entry)
    return name in exact or name.endswith(suffixes)
