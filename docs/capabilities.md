# Discord structural cloning capabilities

This is an API feasibility inventory for bot accounts. It describes what Discord exposes, independently of implementation status. A writable field may still require destination permissions, features, capacity or a particular server state. An absent field can mean restricted visibility.

## Guild configuration

| [Guild resource](https://docs.discord.com/developers/resources/guild) | Read and restore boundary |
|---|---|
| Identity and presentation | Modify name, description, preferred_locale, premium_progress_bar_enabled, icon, splash, discovery_splash and banner. Fetch images by hash from the CDN. Upload image data subject to destination features. Hashes and transformations are server-controlled. |
| Moderation and defaults | Modify verification_level, default_message_notifications and explicit_content_filter. User notification preferences are separate. MFA enforcement needs an owner. Bots cannot transfer ownership. |
| Routing | Remap afk_channel_id, system_channel_id, rules_channel_id, public_updates_channel_id and safety_alerts_channel_id. Copy afk_timeout and system_channel_flags. Preserve nulls. Guild region is deprecated. |
| Features | COMMUNITY, DISCOVERABLE, INVITES_DISABLED and RAID_ALERTS_DISABLED have documented mutation paths. Community requires safety settings and designated channels. Discovery changes public visibility. Preserve destination entitlements. Other feature values are observations unless a dedicated endpoint controls them. |
| Widget | Read and modify enabled and channel_id through widget settings. **Exclude public widget JSON** even from reads. Discord can generate an invite on that request. |
| Welcome screen | Description, enabled state from feature flags, up to five channel entries with descriptions and custom or Unicode emoji. Remap channel and emoji IDs. Check destination eligibility. |
| Onboarding | Replace prompts, options, default_channel_ids, mode and enabled state. Preserve order, titles, prompt types, required, single_select, in_onboarding, option descriptions, roles, channels and emoji. Translate nested emoji to write fields. Track returned IDs. Default mode needs seven defaults, five writable by everyone. Advanced mode also counts questions. |
| Incident actions | Temporary suspension of invites or DMs has a separate endpoint and bounded expiry. Historical incident timestamps cannot be restored. |
| Server-controlled state | Guild ID, owner ID, application ID, vanity code, boost tier and count, capacity fields, NSFW level, approximate counts, join state, computed permissions, availability, discovery eligibility, premium and partner status cannot be assigned as ordinary bot configuration. |
| Integrations | List returns at most 50. Linked accounts, installed applications, managed roles and third-party settings need independent provisioning. Webhook credentials, OAuth grants and application command permissions cannot be transferred as guild settings. |
| Other state | No documented general bot write path for membership screening forms, server guide content or boost perks. Bans, member assignments, invites, events, webhooks and message history have separate lifecycles. |

## Access and channels

| Resource | Read and restore boundary |
|---|---|
| [Roles](https://docs.discord.com/developers/topics/permissions#role-object) | Name, permissions, colors including eligible enhanced colors, hoist, mentionability and eligible icon or Unicode emoji. Position is a separate operation. Bind everyone to the destination guild ID. Managed tags, flags and IDs are assigned by Discord. Administrator does not bypass hierarchy. |
| [Visibility](https://docs.discord.com/developers/topics/permissions#channel-visibility) | Guild channel listing omits channels the bot cannot view. Gateway metadata may be obfuscated. A visible inventory alone cannot certify completeness. |
| [Overwrites](https://docs.discord.com/developers/topics/permissions#permission-overwrites) | Preserve target type, identity, allow and deny as exact decimal bitsets including empty entries. Role IDs change. User IDs are global but membership is local. A missing deny can grant access. Setting MANAGE_ROLES in an overwrite requires Administrator. |
| [Categories and ordering](https://docs.discord.com/developers/resources/guild#modify-guild-channel-positions) | Create categories before children. Apply parent_id, position and full overwrite sets. Sync is equality of parent and child overwrites. Moving with lock_permissions can erase exceptions. Discord resolves ties by ID and groups channel types. |
| [Guild channels](https://docs.discord.com/developers/resources/channel#modify-channel) | Category, text, announcement, voice, stage, forum and media depend on type and features. Preserve applicable name, topic, NSFW, rate_limit_per_user, default_auto_archive_duration, default_thread_rate_limit_per_user and writable flags. Read back normalized values. |
| Voice and stage | bitrate, user_limit, rtc_region and video_quality_mode where accepted. Bitrate depends on tier and type. Stage sessions, connected users and voice status are separate live state. |
| Forum and media | Preserve available_tags with moderation and emoji, default_reaction_emoji, default_sort_order, applicable default_forum_layout and supported flags. Remap generated tag IDs. Media eligibility is server-controlled. |
| Threads and posts | Guild channel listing excludes threads. Active and archived listings are separate and visibility-dependent. Threads inherit permissions. Forum and media posts require a starter message. Original authors, timestamps, counters, pins and message IDs cannot be reproduced by channel creation. DMs and directory channels have no ordinary guild creation path. |

## Expressions and automation

| Resource | Read and restore boundary |
|---|---|
| [Emoji](https://docs.discord.com/developers/resources/emoji) | Name, image, animation and restricted role list. Resolve every role before creation. Upload limit 256 KiB. Managed emoji require their integration. |
| [Stickers](https://docs.discord.com/developers/resources/sticker) | Name, description, tags and multipart file. Check 320 × 320, 512 KiB, animation length and format. Lottie requires a verified or partnered guild. Standard packs are external. |
| [Soundboard](https://docs.discord.com/developers/resources/soundboard) | Name, volume, custom emoji ID or Unicode and MP3/Ogg data. Maximum 5.2 seconds and 512 KB. Default sounds are global. |
| [Asset delivery](https://docs.discord.com/developers/reference#image-formatting) | Download Discord-served variants. Original upload bytes may be unavailable. Expression files cannot be patched in place. Replacements receive new IDs. Creator and availability are server-controlled. |
| [AutoMod](https://docs.discord.com/developers/resources/auto-moderation) | Name, event, trigger, trigger metadata, actions and metadata, enabled state, exempt roles and channels. Remap alert channels. Trigger type is immutable. Limits include six keyword rules, one per other documented trigger, 20 exempt roles and 50 exempt channels per rule. Creator is assigned. |

## Client constraints

[discord.py](https://discordpy.readthedocs.io/en/stable/api.html) exposes guild operations and typed channel models. A cached role or member lookup can be incomplete. A single role calculation omits member-specific overrides. Compare raw overwrite inputs independently from resolved access. Respect [Discord rate limits](https://docs.discord.com/developers/topics/rate-limits), including retry delays and per-guild emoji limits. A lost response to a create request leaves the outcome uncertain.

## Template compatibility

[Discord's template guide](https://support.discord.com/hc/en-us/articles/360041033511-Server-Templates) documents a ceiling of 1,000 channel-level role overwrites and exclusions for community channel types. The [template API](https://docs.discord.com/developers/resources/guild-template) represents a partial guild with placeholder identities. Neither specifies member overwrite coverage. Direct channel creation avoids submitting an aggregate template. Individual endpoint and guild limits still apply.

A regression fixture should distribute more than 1,000 distinct channel and role pairs across many channels, then verify each pair independently. Include synchronized children, one unsynchronized exception, and additional member entries. Removing a single deny must fail verification even if the displayed parity percentage rounds to 100%.
