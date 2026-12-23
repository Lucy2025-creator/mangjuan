# 进度与新增来源报告

生成时间：2026-12-09 21:37:48

## 一、进程

- 可读性扫描 `audit-loop/sweep_readable.py`：运行中（pid 56492，服务 8765）
- 来源扩展 `audit-loop/expand_sources.py`：**已完成**，2,845 个候选域名全探完，用时 891 秒
- 旧源检索 `audit-loop/discover_sources.py`：运行中（pid 38592）
- 扩展版服务：8766 端口（pid 32528），已加载 425 个来源

## 二、扫描进度

- 已扫题名 9,250 / 230,621，可读 2,048（占已扫 22.1%，占全基线 0.888%）
- 可读来源前列：tapas 774、dongmanla 430、wmanhua 335、dex 230、nami 66、wmh1234 48

## 三、新来源总量

| 状态 | 站点数 | 含义 |
| --- | ---: | --- |
| readable | 33 | 首话正文图直连 >5KB |
| listed | 294 | 取到章节目录，图页失败 |
| no_search | 1070 | 首页可开但无检索入口 |
| http403 | 452 | Cloudflare/权限拦截 |
| unreachable | 786 | 域名失效或连接失败 |
| 其他 HTTP | 210 | 4xx/5xx |

## 四、已接入应用、端到端验证通过的新来源（6 个）

| 源 ID | 站点 | 语言 | 章节数 | 首话页数 | 首图字节 | 验证书名 |
| --- | --- | --- | ---: | ---: | ---: | --- |
| ws-mangakakalot | Mangakakalot.fun | en | 1,832 | 6 | 267,902 | Tales of Demons and Gods |
| ws-mangahub | MangaHub | en | 1,833 | 6 | 316,094 | Tales of Demons and Gods |
| ws-1manga | 1Manga.co | en | 1,832 | 6 | 267,902 | Tales of Demons and Gods |
| ws-mangack | Mangack | en | 2 | 1 | 1,152,336 | Tales of Demons and Gods chapter 5 |
| ws-mangataro | MangaTaro | en | 1 | 2 | 79,323 | Tales of Demons and Gods |
| ws-roliascan | Rolia Scan | en | 1 | 1 | 79,323 | Tales of Demons and Gods |

## 五、探测为 readable、但端到端未通过的来源（逐条）

| 站点 | 名称 | 语言 | 主题 | 探测页数 | 探测图字节 | 当前状态 |
| --- | --- | --- | --- | ---: | ---: | --- |
| aquamanga.io | Aqua Manga | en | madara | 8 | 7,497 | 已注册未验证 |
| arabmanhwa.com | ArabManhwa | ar | unknown | 30 | 259,520 | 已注册未验证 |
| furyosociety.com | FuryoSquad | fr | unknown | 28 | 249,305 | 已注册未验证 |
| heavenmanga.com | HeavenManga | es | madara | 3 | 1,365,959 | 已注册未验证 |
| hentailek.com | هنتاي ليك | ar | unknown | 50 | 14,942 | 已注册未验证 |
| hentailoop.com | HentaiLoop | all | wordpress | 1 | 804,810 | 已注册未验证 |
| komiknextgonline.com | Komik Next G Online | id | wordpress | 60 | 88,888 | 已注册未验证 |
| mangafox.fun | MangaFox.fun | en | unknown | 1 | 28,673 | 已注册未验证 |
| mangahere.onl | MangaHere.onl | en | unknown | 6 | 195,352 | 已注册未验证 |
| mangareader.site | MangaReader.site | en | mangareader | 1 | 19,387 | 已注册未验证 |
| mangatoday.fun | MangaToday | en | unknown | 1 | 28,673 | 已注册未验证 |
| mangaworld.ac | MangaWorld | it | unknown | 16 | 360,908 | 已注册未验证 |
| mangaworld.me | Mangaworld | it | unknown | 16 | 360,908 | 已注册未验证 |
| mangaworldadult.net | MangaWorldAdult | it | unknown | 162 | 32,696 | 已注册未验证 |
| manhwa18.com | Manhwa18 | en | unknown | 8 | 517,831 | 已注册未验证 |
| manhwaddict.com | Manhwaddict | en | unknown | 14 | 1,075,551 | 已注册未验证 |
| manhwaonline.org | ManhwaOnline | en | unknown | 22 | 41,812 | 已注册未验证 |
| manhwatop.com | Manhwatop | en | madara | 53 | 143,450 | 已注册未验证 |
| natsu.id | Natsu | id | unknown | 18 | 116,046 | 已注册未验证 |
| onemanga.info | OneManga.info | en | unknown | 1 | 116,383 | 已注册未验证 |
| rawkuma.net | Rawkuma | ja | wordpress | 24 | 450,039 | 已注册未验证 |
| rdscans.com | RD Scans | en | madara | 22 | 689,513 | 已注册未验证 |
| read.yagami.me | YagamiProject | ru | unknown | 3 | 4,712,300 | 已注册未验证 |
| reader.mangatellers.gr | Mangatellers | en | unknown | 1 | 414,326 | 已注册未验证 |
| syosetu.toys | Syosetu (Unoriginal) | ja | madara | 1 | 66,399 | 已注册未验证 |
| thegirlfromrandomchatting.com | The Girl from Random C | en | wordpress | 1662 | 206,463 | 已注册未验证 |
| transfusionscomic.com | Transfusions | en | unknown | 9 | 114,006 | 已注册未验证 |

## 六、listed（有目录、图页失败）来源（逐条）

| 站点 | 名称 | 语言 | 主题 | 目录页数 |
| --- | --- | --- | --- | ---: |
| 02.ngomik.cc | Ngomik (unoriginal) | id | mangareader | 0 |
| 108read.com | 108Read | th | wordpress | 0 |
| 18porncomic.com | 18 Porn Comic | en | unknown | 0 |
| 4khd.com | 4KHD | all | wordpress | 0 |
| aethonwebcomics.com | Aethon Webcomics | en | wordpress | 0 |
| akazascans.org | Akaza Scans | en | wordpress | 0 |
| allporncomic.io | AllPornComic.io | en | madara | 0 |
| anikiga.com | Anikiga | tr | madara | 0 |
| animexnovel.com | AnimeXNovel | pt-BR | wordpress | 0 |
| anzmanga25.com | AnzManga | es | unknown | 0 |
| anzmangashd.com | AnzMangasHd | es | unknown | 0 |
| apcomics.org | AP Comics | en | madara | 0 |
| arabtaku.com | Arabtaku | ar | mangareader | 0 |
| areakomik.com | Area Komik | id | wordpress | 0 |
| arenascan.com | Arena Scans | en | mangareader | 0 |
| arthurscan.xyz | Arthur Scan | pt-BR | madara | 0 |
| artlapsa.com | Art Lapsa | en | unknown | 0 |
| asterscans.com | Aster Scans | en | wordpress | 0 |
| astralscans.site | Astral Scans | id | mangareader | 0 |
| athreascans.com | Athrea Scans | en | mangareader | 0 |
| awkwardzombie.com | Awkward Zombie | en | unknown | 0 |
| bacakomik.my | BacaKomik | id | wordpress | 0 |
| bacakomik.pics | BacaKomik.pics | id | wordpress | 0 |
| baramangaonline.com | Bara Manga Online | all | madara | 0 |
| bestporncomix.com | PornComix | en | wordpress | 0 |
| beyondtheataraxia.com | Beyond The Ataraxia | it | madara | 0 |
| brasilhentai.com | Brasil Hentai | pt-BR | wordpress | 0 |
| bunmanga.com | Bun Manga | en | madara | 0 |
| bymichiby.com | Bymichi Scan | es | mangareader | 0 |
| cafecomyaoi.com.br | Café com Yaoi | pt-BR | madara | 0 |
| cartoonporn.to | CartoonPorn | en | madara | 0 |
| ciao.shogakukan.co.jp | Ciao Plus | ja | wordpress | 0 |
| cn.webmota.com | 包子漫画简体 | zh | unknown | 0 |
| cocomic.co | Cocomic | en | madara | 0 |
| comic-days.com | Comic Days | ja | unknown | 0 |
| comic.hypergryph.com | 泰拉记事社 | zh | unknown | 0 |
| comicaurora.com | Aurora | en | wordpress | 0 |
| comichubfree.com | ComicHubFree | en | unknown | 0 |
| comics18.org | Comics18 | es | wordpress | 0 |
| comicsvalley.com | ComicsValley | en | madara | 0 |
| commitstrip.com | Commit Strip | en | wordpress | 0 |
| corocoro.jp | Corocoro Online | ja | unknown | 0 |
| cosplaytele.com | CosplayTele | all | wordpress | 0 |
| covendasbruxonas.com | Coven Scan | pt-BR | madara | 0 |
| cubari.moe | Cubari | en | unknown | 0 |
| cucumbermanga.com | Cucumber Manga | en | madara | 10 |
| dassouscan.com | Dassou Scan | fr | unknown | 0 |
| dojing.net | Dojing.net | id | mangareader | 0 |
| doujin69.com | Doujin69 | th | wordpress | 0 |
| doujinshell.net | DoujinsHell | es | madara | 0 |
| dresdencodak.com | Dark Science | en | wordpress | 0 |
| es.fsicomics.com | FSI Comics | es | wordpress | 0 |
| eternalmangas.org | EternalMangas | es | unknown | 0 |
| evascans.net | Eva Scans | en | mangareader | 0 |
| exhentai.net.br | ExHentai.net.br | pt-BR | wordpress | 0 |
| existentialcomics.com | Existential Comics | en | unknown | 0 |
| faichisubs.com | FaichiSubs | tr | unknown | 0 |
| femjoyhunter.com | Femjoy Hunter | all | wordpress | 0 |
| fr.fsicomics.com | FSI Comics | fr | wordpress | 0 |
| freeadultcomix.com | Free Adult Comix | en | wordpress | 0 |
| gaoqingpao.com | Gaoqingpao | all | wordpress | 0 |
| gcomics.online | Gcomics | es | wordpress | 0 |
| gdscans.com | GalaxyDegenScans | en | madara | 0 |
| god-doujin.com | God-Doujin | th | wordpress | 0 |
| gourmetsupremacy.com | Gourmet Scans | en | madara | 0 |
| grabber.zone | Grabber Zone | all | madara | 0 |
| grrlpowercomic.com | Grrl Power Comic | en | wordpress | 0 |
| guya.cubari.moe | Guya | en | unknown | 0 |
| hanamiheaven.org | Hanami Heaven | pt-BR | madara | 0 |
| hanman18.com | HANMAN18 | zh | unknown | 0 |
| harimanga.co.uk | HariManga.co.uk | en | madara | 4 |
| hentai-archive.com | HentaiArchive | it | wordpress | 0 |
| hentai-ita.net | Hentai ITA | it | wordpress | 0 |
| hentai20.io | Hentai20 | en | madara | 0 |
| hentai4free.net | Hentai4Free | en | madara | 0 |
| hentaicrot.com | Hentai Crot | id | wordpress | 0 |
| hentaidatia.com | Hentai da Tia | pt-BR | wordpress | 0 |
| hentaideck.com | HentaiDeck | en | madara | 0 |
| hentaidesi.com | Hentai Desi | en | mangareader | 0 |
| hentaifusion.me | Hentai Fusion | pt | wordpress | 0 |
| hentaikai.com | Hentai Kai | pt | wordpress | 0 |
| hentailib.me | HentaiLib | ru | unknown | 0 |
| hentaixcomic.com | HentaiXComic | en | madara | 0 |
| hentaixdickgirl.com | HentaiXDickgirl | en | madara | 0 |
| hentaiyaoi.net | Hentai Yaoi | pt-BR | wordpress | 0 |
| horahentai.com | Hora Hentai | pt-BR | wordpress | 0 |
| hotcabaretscan.com | Hot Cabaret Scan | pt-BR | madara | 0 |
| ilikecomix.com | ILikeComix | en | wordpress | 0 |
| incase.buttsmithy.com | Buttsmithy | en | wordpress | 0 |
| inkora.spacely.tech | Inkora | en | unknown | 0 |
| inu-manga.net | Inu Manga | th | mangareader | 0 |
| it.fsicomics.com | FSI Comics | it | wordpress | 0 |
| ithinkilikeyou.net | I Think I Like You | all | wordpress | 0 |
| kaliscan.org | KaliScan.org (unorigin | en | madara | 0 |
| kanzenin.info | Kanzenin | id | mangareader | 0 |
| kazokuden.com | Kazoku Den | es | madara | 0 |
| keikomik.net | Keikomik | id | unknown | 0 |
| kemono.cafe | Kemono Café | en | wordpress | 0 |
| kensscan.com | Kensscan | en | madara | 0 |
| killsixbilliondemons.com | KillSixBillionDemons | en | wordpress | 0 |
| kingcomix.com | KingComiX | en | wordpress | 0 |
| kingofshojo.com | King of Shojo | en | mangareader | 0 |
| kitsunedawn.com | Kitsune Dawn | en | unknown | 0 |
| kitsuneyako.com | Point Zero Toons | pt-BR | wordpress | 0 |
| ko.manga24.net | 망가24 | ko | madara | 0 |
| komikdewasa.mom | Komik Dewasak | id | mangareader | 0 |
| komikindo.ch | KomikIndoID | id | wordpress | 0 |
| komikindo.click | Komikindo | id | mangareader | 0 |
| komikmu.top | Komikmu | id | mangareader | 0 |
| komikpoi.com | KomikPoi | id | wordpress | 0 |
| komikstation.org | Komik Station | id | wordpress | 0 |
| komiktap.info | Komiktap | id | mangareader | 0 |
| kr.xchina.co | 小黄书 | ko | unknown | 0 |
| lagoonscans.com | Lagoon Scans | en | mangareader | 0 |
| lapkzone.com | Lapkzone | pt-BR | wordpress | 0 |
| laviniafansub.my | Lavinia Fansub | tr | madara | 0 |
| lector-mangas.lat | LectorManga.lat | es | unknown | 0 |
| lector.lolivault.net | Lolivault | es | wordpress | 0 |
| lector.pzykosis666hfansub.com | Pzykosis666HFansub | es | wordpress | 0 |
| lectorhentai.com | Lector Hentai | es | unknown | 0 |
| lectorhub.j5z.xyz | Jeaz Scans | es | unknown | 0 |
| lectortmo.vip | LectorTMO (unoriginal) | es | unknown | 0 |
| leemiau.com | LectorMiau | es | mangareader | 0 |
| lelmanga.com | Lelmanga | fr | mangareader | 0 |
| lermangaonline.com.br | LerMangaOnline | pt | wordpress | 0 |
| lianscans.com | LianScans | id | wordpress | 0 |
| lilymanga.net | Lily Manga | en | madara | 0 |
| lovesjane.site | Lovesjane Scans | en | madara | 0 |
| luminaretranslations.com | Luminare Translations | en | wordpress | 0 |
| m1.manhwalist.my.id | Manhwa List | id | mangareader | 0 |
| manga.adonisfansub.com | AdonisFansub | tr | wordpress | 0 |
| manga.honkaiimpact3.com | Honkai Impact 3rd | en | unknown | 0 |
| manga.io.vn | DocTruyen5s | vi | unknown | 0 |
| mangablackcat.com | MangaBlackCat | th | unknown | 0 |
| mangacrazy.net | MangaCrazy | all | madara | 22 |
| mangadraft.com | MangaDraft | all | unknown | 0 |
| mangadrama.com | Manga Drama | en | wordpress | 0 |
| mangafree.info | Jinmangas | en | madara | 0 |
| mangagg.com | MangaGG | en | madara | 0 |
| mangaisekaithai.net | MangaIsekaiThai | th | madara | 0 |
| mangakatana.com | MangaKatana | en | unknown | 0 |
| mangakawaii.fr | Mangakawaii | fr | unknown | 0 |
| mangalivre.blog | Manga Livre Blog | pt-BR | wordpress | 0 |
| mangalivre.to | Manga Livre.to | pt-BR | madara | 0 |
| mangamac.com | MangaMAC | tr | unknown | 0 |
| mangamori.dev | MangaMori | vi | unknown | 0 |
| mangamukai.com | Manga Mukai | es | wordpress | 0 |
| mangamura.me | Manga Mura | ja | mangareader | 1 |
| manganel.me | MangaNel | en | unknown | 0 |
| mangaonline.love | Manga Online | pt-BR | wordpress | 0 |
| mangaplexe.com | Mangaplexe | fr | wordpress | 0 |
| mangapoi.io | Mangapoi | id | wordpress | 0 |
| mangarawjp.net | MangaRawJP | ja | unknown | 0 |
| mangaruhu.com | MangaRuhu | tr | wordpress | 0 |
| mangastep.com | Mangastep | th | wordpress | 0 |
| mangasushi.org | Mangasushi | en | madara | 0 |
| mangatime-square.com | Manga Time Square | ja | unknown | 0 |
| mangatv.net | Manga  TV | es | unknown | 0 |
| manhua.sfacg.com | 菠萝包漫画 | zh | unknown | 0 |
| manhuahot.com | ManhuaHot | en | madara | 0 |
| manhuanext.com | Manhuanext | en | madara | 5 |
| manhuascans.org | Goda | en | unknown | 0 |
| manhwaden.com | ManhwaDen | en | madara | 14 |
| manhwadesu.rest | ManhwaDesu | id | mangareader | 0 |
| manhwafan.com | ManhwaFan | en | madara | 4 |
| manhwagalaxy.com | ManhwaGalaxy | en | unknown | 5 |
| manhwanex.com | ManhwaNex | en | madara | 0 |
| manhwareads.com | Manhwa Reads | en | madara | 0 |
| manhwaz.com | ManhwaZ | en | madara | 0 |
| megabanana.mx | MegaBanana | es | wordpress | 0 |
| mehgazone.com | Mehgazone | en | wordpress | 0 |
| melapelacomics.com | Melapela Comics | es | madara | 0 |
| merlinmanga.com | Merlin Manga | tr | madara | 0 |
| metarthunter.com | Metart Hunter | all | wordpress | 0 |
| mgread.io | Mgread.io | en | wordpress | 0 |
| mihentai.com | MiHentai | id | wordpress | 0 |
| mihentai.net | Mihentai | id | wordpress | 0 |
| mikagogo.com | 米卡插画 | zh | wordpress | 0 |
| mindafansub.nl | Minda Fansub | tr | madara | 0 |
| mirrorkomik.info | MirrorKomik | id | unknown | 16 |
| monopolymanhua.com | Monopoly Scan | es | madara | 0 |
| moondaisyscans.pro | Moon Daisy Scans | tr | mangareader | 0 |
| mycomiclist.org | MyComicList | en | unknown | 0 |
| mynimeku.com | MyNimeku | id | wordpress | 0 |
| nabicix.com | Koreli Scans | tr | mangareader | 0 |
| nebulosascan.com | Nebulosa Scan | pt-BR | madara | 0 |
| nekoproject.org | NekoScans | es | mangareader | 0 |
| nhentaiyaoi.com | nHentai Yaoi | all | madara | 0 |
| niji-translations.com | Niji Translations | ar | madara | 0 |
| ninjacomics.xyz | Ninja Scan | pt-BR | madara | 0 |
| nocfsb.com | Nocturne Summer | pt-BR | madara | 0 |
| nonafansub.com | Nona Fansub | tr | madara | 0 |
| noromax02.my.id | Noromax | id | wordpress | 0 |
| ntr-manga.net | NTR-Manga | th | wordpress | 0 |
| ocecomic.com | OceComic | en | unknown | 0 |
| ohjoysextoy.com | Oh Joy Sex Toy | en | wordpress | 0 |
| olympustaff.com | TeamXNovel | ar | unknown | 0 |
| online.seinagi.org.es | Seinagi | es | unknown | 6 |
| orion-scans.com | Orion Scans | en | unknown | 0 |
| pianmanga.me | PianManga | en | madara | 0 |
| piescans.com | Piescans | tr | wordpress | 0 |
| pixhentai.com | Pix Hentai | id | wordpress | 0 |
| pizzariacomics.com | PizzariaScan | pt-BR | wordpress | 0 |
| pmatehunter.com | Playmate Hunter | all | wordpress | 0 |
| politeandgood.com | Broccoli Soup | en | unknown | 0 |
| quadrinhosdesexo.com | Quadrinhos de Sexo | pt-BR | wordpress | 0 |
| r1.richtoon.top | RichtoScan | es | madara | 0 |
| rackusreads.com | Rackus | en | mangareader | 0 |
| rakuentranslations.com | Rakuen Translations | es | mangareader | 0 |
| ranoa.lat | Ranoa | es | unknown | 0 |
| rawbaka.site | RawBaka | ja | wordpress | 0 |
| rawdex.net | RawDEX | ko | madara | 0 |
| rawfree.news | Rawfree | ja | wordpress | 0 |
| rawlazy.io | RawLazy | ja | wordpress | 0 |
| read-horimiya.online | Read Horimiya Online | en | wordpress | 0 |
| readberserk.com | Read Berserk Manga | en | wordpress | 1 |
| reader.deathtollscans.net | Death Toll Scans | en | unknown | 5 |
| reader.decadencescans.com | Decadence Scans | en | madara | 0 |
| reader.seinagi.org.es | Seinagi | en | unknown | 4 |
| revistasequadrinhos.com | Revistas e Quadrinhos | pt | wordpress | 0 |
| ritharscans.com | RitharScans | en | unknown | 0 |
| rokaricomics.com | RokariComics | en | wordpress | 0 |
| rookie.shonenjump.com | Jump Rookie! | ja | unknown | 0 |
| rosyscans.com | Rosyscans | id | mangareader | 0 |
| rubycomics.net | Ruby Comics | en | madara | 10 |
| ruhmanga.net | Manga Ruhu | tr | wordpress | 0 |
| rule34comic.party | Rule34Comic | en | unknown | 0 |
| sasangeyou.net | Sasangeyou | id | mangareader | 0 |
| scantrad-union.com | Scantrad Union | fr | madara | 0 |
| scythescans.com | Scythe Scans | en | mangareader | 0 |
| seraphic-deviltry.com | SeraphicDeviltry | en | madara | 0 |
| siyahmelek.my | Siyah Melek | tr | wordpress | 0 |
| slow-manga.net | Slow Manga | th | wordpress | 0 |
| smbc-comics.com | Saturday Morning Break | en | unknown | 0 |
| spanish.seraphic-deviltry.com | SeraphicDeviltry | es | madara | 0 |
| speed-manga.com | Speed Manga | th | mangareader | 0 |
| spiderscans.xyz | SpiderScans | en | wordpress | 0 |
| squadxfbs.com | Fleur Blanche | pt-BR | madara | 0 |
| superhentai.blog | Super Hentai | pt-BR | wordpress | 0 |
| superhq.net | SuperHQ | pt-BR | wordpress | 0 |
| susunova.xyz | Susunova | all | unknown | 0 |
| swordmangas.com | SwordMangas | es | unknown | 0 |
| swordscomic.com | Swords Comic | en | unknown | 0 |
| tanuki-manga.net | Tanuki-Manga | th | mangareader | 0 |
| thedrawplay.com | The Draw Play | en | wordpress | 0 |
| tiamanhwa.com | Tia Manhwa | pt-BR | madara | 0 |
| tioscomic.com | The Interpretation of  | en | wordpress | 0 |
| toomtam-manga.com | ToomTam-Manga | th | wordpress | 0 |
| toonhunter.com | ToonHunter | th | mangareader | 0 |
| toonlook.com | ToonLook | all | wordpress | 0 |
| topcomicporno.com | TopComicPorno | es | madara | 0 |
| topmanhua.net | TopManhua.net | en | madara | 20 |
| trmangaoku.com | Türkçe Manga Oku | tr | madara | 0 |
| truyenhentai18.net | Truyện Hentai 18+ | vi | wordpress | 0 |
| truyentvn.net | TruyenTVN | vi | wordpress | 0 |
| tw.webmota.com | 包子漫画+ | zh | unknown | 0 |
| twbzmg.com | 包子漫画章节 | hant | unknown | 0 |
| uchuujinmangas.com | Uchuujin Projects | es | mangareader | 0 |
| undertranslations.com | UnderTranslations | es | mangareader | 0 |
| up-manga.com | Up-Manga | th | mangareader | 0 |
| utsukushii-bg.com | Utsukushii | bg | unknown | 0 |
| v2.shlib.life | SlashLib | ru | unknown | 0 |
| visormanga.com | VisorManga (unoriginal | es | unknown | 0 |
| w14.maid-sama.com | Read Maid Sama Manga O | en | wordpress | 0 |
| w2.ruridragon.com | RuriDragon Manga Onlin | en | wordpress | 0 |
| w21.1punchman.com | One Punch Man Online | en | wordpress | 151 |
| w22.thebeginningaftertheendmanga.com | Read The Beginning Aft | en | wordpress | 0 |
| w85.thetowerofgod.com | Tower Of God Manga Onl | en | mangareader | 0 |
| w9.kaijimanga.com | Kaiji Manga Online | en | wordpress | 0 |
| web-ace.jp | Young Ace UP | ja | unknown | 0 |
| webmota.com | 包子漫畫 | zh | unknown | 0 |
| webtoonlib.to | WebtoonLib | en | unknown | 0 |
| webtoonoku.org | WebtoonOku | tr | wordpress | 0 |
| ww11.readonepiece.com | ReadOnePiece | en | unknown | 81 |
| ww13.readonepiece.com | Read One Piece Manga O | en | unknown | 81 |
| ww2.readichithewitch.com | Read Ichi the Witch Ma | en | unknown | 99 |
| ww2.readkagurabachimanga.com | Read Kagurabachi Manga | en | unknown | 115 |
| ww3.bluelockread.com | Read Blue Lock Manga O | en | unknown | 149 |
| ww6.readkingdom.com | Read Kingdom Manga Onl | en | unknown | 115 |
| ww7.readopm.com | Read One-Punch Man Man | en | wordpress | 0 |
| ww8.read7deadlysins.com | Read Nanatsu no Taizai | en | unknown | 143 |
| ww9.readfairytail.com | Read Fairy Tail & Eden | en | unknown | 1 |
| x5.h-chan.me | Хентай-тян | ru | unknown | 0 |
| xn--l3c0azab5a2gta.com | สดใสเมะ | th | mangareader | 0 |
| xoxocomic.com | XOXO Comics | en | unknown | 0 |
| xxl.hentaichan.live | HenChan | ru | unknown | 0 |
| xyzcomics.com | XYZ Comics | en | wordpress | 0 |
| yakshacomics.com | YakshaComics | en | madara | 0 |
| yaoimangaonline.com | Yaoi Manga Online | all | wordpress | 0 |
| ycscan.com | YcScan | pt | madara | 0 |
| yurionair.top | Yuri on Air | pt-BR | madara | 0 |
| zazamanga.com | Zazamanga | en | madara | 4 |
| zettahq.com | ZettaHQ | pt-BR | wordpress | 0 |
| zonatmo.to | Zonatmo.to (unoriginal | es | wordpress | 0 |

## 七、旧源检索（discover）

- 目标题名 70,874；已处理 1,172
- 命中可读新目标 9；无同一作品 130；出错 1033
- 出错原因前五：
  - 检索失败 timed out → 1033

## 八、结论

1. 应用来源从 153 扩到 425（270 个新源注册），其中 6 个端到端可读，33 个探测层可读。
2. 新源集中在英文聚合站与 WordPress 主题站，对 globalcomix 独占的 31,745 条自出版书目无覆盖（8 条抽样 0 命中）。
3. 待办：① 浏览器抓取 globalcomix（32k 条唯一出路）；② listed 294 个站点修图页提取；③ discover 的 1,033 条错误需要重试。

---

## 追加：新源"总在 153 之后失败"的根因与修复（2026-12-09 22:40）

三个独立故障叠在一起，表现就是"旧 153 个搜完，后面的新源全部失败"：

1. **新源被排除在聚合搜索之外。** 注册时把 270 个新源同时塞进了 `CANDIDATE_SOURCES`，而聚合搜索的 active 列表条件是 `source not in CANDIDATE_SOURCES`，所以新源一次都没被真实查询，服务端来源数却仍是 425。已改为独立的 `EXTRA_IDS` / `EXTRA_HOMES`，不再混用候选标记。
2. **新源被送进了不认识它的检索函数。** 新源走的是 `searched() → fetch_results()`，那里没有 ws-* 分支，单源要卡到 90 秒上限才放弃。已改为新源走独立 `extra_search()`：直接调 `wpsites.search(query, home)`，结果按标题规范化打分，不再过 fetch_results。
3. **新源检索函数引用了不存在的属性。** `extra_search` 里读 `reading.EXTRA_SOURCES`，而 reading.py 从未定义过该属性，抛 `AttributeError` 直接把 NDJSON 流打断——这就是截图里的"检索连接提前关闭"。已改为读 server 侧维护的 `EXTRA_HOMES`。

同时把聚合搜索的收尾补齐：60 秒上限到点后，未返回的来源现在逐个补发 `timeout` 事件，`end` 事件带 `searched` 字段，界面不会停在半截。

### 实测（8765，本轮构建）

| 查询 | 耗时 | 来源事件 | 结果条数 | 命中新源 |
| --- | --- | --- | --- | --- |
| Solo Leveling | 63.6s | 425 / 超时 1 | 25 | ws-mangataro 4、ws-roliascan 3、ws-mangack 2、ws-onemanga 1 |
| One Piece | 61.3s | 425 / 超时 1 | 32 | ws-mangakakalot 3、ws-1manga 3、ws-roliascan 1、ws-heavenmanga 1、ws-mangack 1 |
| 单源 ws-roliascan | 30.9s | 1 | 3 | — |
| 单源 ws-mangack | 45.1s | 1 | 2 | — |

界面上限也随之变化：`/api/sources` 现在 **428 个来源 / 270 个新源 / 86 个内读**（此前 153 / 0 / 78）。十个实例 8765–8774 全部重启为本轮构建。

### 新源检索进程

旧 `discover_sources.py`（走旧 153 源聚合检索）已停，换成 `audit-loop/discover_extra.py`：只打新源，按题名语言挑源，命中后验证 目录 → 首话 → 首图，通过才写回 `sweep.sqlite3`。

- 待检索 64,822 条，并发 24 个题名，实测约 0.4 条/秒，全量约 45 小时
- 进度写 `audit-loop/DISCOVER-EXTRA-STATUS.md`

### 仍未打通

- **新源内读未接通**：`reader` 仍为 false，`/api/contents`、`/api/image` 没有 ws-* 分支，点击新源结果只能跳原站。要接 `reading.py` 的 manifest / valid_chapter / valid_image 三处。
- **语种缺口**：270 个新源里英文 112、日文仅 13、中文仅 6；而待检索题名里英文 38,126、日文 24,130、中文 2,566。日文是最大空白，需要继续按日文站点扩源。

---

## 第三轮：新源接通内读，并逐个跑通「目录→首话→首图」（2026-12-09 23:10）

### 内读不再是 false

新源原来 eader=false，点进去只能跳原站。现在 eading.py 加了三条通用规则：

1. **URL 白名单**：新源只放行本站域名的 https 页面（alid_extra_chapter），别站 URL 一律拒；
2. **图床放行**：alid_extra_image 先放行同站与同注册域，再放行章节页实际引用过的图床（emember_extra_images 动态记账，很多站图在 imgx.mghcdn.com 这类独立 CDN 上），最后留 wp.com 系 CDN；
3. **目录与章节分流**：wpsites.is_chapter() 判定，是章节页走 ead() 取图，否则走 directory() 取目录。

/api/contents 也补了新源分支，快扫与阅读器都能拿到目录。

### 目录排序修好了（此前的真 bug）

mangakakalot.fun 的作品页里混着侧栏别的作品链接，原来的实现把这些也收进目录、还按页面顺序反转，结果"第一话"指向 eturn-of-the-mount-hua-sect/chapter-191——张冠李戴。现在：

- 按作品 slug 过滤，只留本站本作品的章节链接；
- 话号优先从 URL 末段取（chapter-12.5），标题里的日期不参与，避免 "#2 - Solo Leveling 211-06-2018" 这种脏标题污染排序；
- 侧栏的章节 ID 链接（chapter-404758.5）按量级剔除，同一话号重复项取最干净的那条。

实测：solo-leveling_101 从"377 话乱序 + 首话错"变成"204 话、chapter-0 起始、6 页、首图 298,950 字节"。

### 270 个新源的全量可用性验收

udit-loop/verify_extra_read.py：检索（按站点语种换词）→ 目录 → 首话 → 首图 >5KB，检索不中就退回首页作品验证，只看"这个站到底能不能在应用里读"。

结果：**270 个里 30 个真能内读**（此前只有 6 个），清单写进 sources-extra-readable.json，明细在 udit-loop/sources.sqlite3 的 erified 表。

| 来源 ID | 名称 | 语种 | 目录话数 | 首话页数 | 首图字节 | 命中方式 |
| --- | --- | --- | --- | --- | --- | --- |
| `ws-1manga` | 1Manga.co | en | 204 | 6 | 298,950 | 检索 Solo Leveling |
| `ws-aquamanga` | Aqua Manga | en | 944 | 8 | 7,497 | 首页 |
| `ws-arabmanhwa` | ArabManhwa | ar | 26 | 15 | 395,776 | 首页 |
| `ws-areakomik` | Area Komik | id | 1 | 16 | 507,852 | 检索 One Piece |
| `ws-dassouscan` | Dassou Scan | fr | 14 | 28 | 271,002 | 首页 |
| `ws-furyosociety` | FuryoSquad | fr | 17 | 28 | 511,345 | 首页 |
| `ws-grrlpowercomic` | Grrl Power Comic | en | 1 | 6 | 40,275 | 首页 |
| `ws-kitsunedawn` | Kitsune Dawn | en | 6 | 2 | 584,783 | 首页 |
| `ws-komiknextgonli` | Komik Next G | id | 1 | 1 | 88,888 | 首页 |
| `ws-mangack` | Mangack | en | 1,127 | 57 | 192,478 | 检索 One Piece |
| `ws-mangafox` | MangaFox.fun | en | 117 | 6 | 264,334 | 首页 |
| `ws-mangahere` | MangaHere.onl | en | 121 | 6 | 89,158 | 首页 |
| `ws-mangahub` | MangaHub | en | 1,133 | 6 | 188,686 | 首页 |
| `ws-mangakakalot` | Mangakakalot.fun | en | 1,226 | 6 | 159,252 | 检索 One Piece |
| `ws-mangareader` | MangaReader.site | en | 1,978 | 6 | 188,101 | 首页 |
| `ws-mangataro` | MangaTaro | en | 1 | 2 | 73,768 | 检索 One Piece |
| `ws-mangatoday` | MangaToday | en | 24 | 6 | 1,296,620 | 首页 |
| `ws-manhwaddict` | Manhwaddict | en | 52 | 14 | 1,075,551 | 首页 |
| `ws-manhwaonline` | ManhwaOnline | en | 325 | 22 | 41,812 | 首页 |
| `ws-manhwatop` | Manhwatop | en | 10 | 15 | 548,234 | 首页 |
| `ws-onemanga` | OneManga.info | en | 76 | 6 | 460,798 | 检索 Solo Leveling |
| `ws-rawkuma` | Rawkuma | ja | 5 | 56 | 545,077 | 首页 |
| `ws-reader` | Mangatellers | en | 1 | 1 | 414,326 | 首页 |
| `ws-roliascan` | Rolia Scan | en | 1 | 1 | 116,656 | 检索 One Piece |
| `ws-transfusionsco` | Transfusions | en | 12 | 9 | 114,006 | 首页 |
| `ws-ww13` | Read One Piece Manga | en | 1,214 | 57 | 345,017 | 首页 |
| `ws-ww2` | Ichi the Witch | en | 109 | 52 | 401,398 | 首页 |
| `ws-ww3` | Blue Lock | en | 379 | 76 | 192,080 | 首页 |
| `ws-ww8` | Nanatsu no Taizai | en | 267 | 72 | 296,659 | 首页 |
| `ws-ww9` | Fairy Tail & Edens | en | 231 | 35 | 258,254 | 首页 |

### 当前一句话状态

- 面板：**162 个搜索来源 + 270 个新源，内读 87**（旧的 153 上限已经不在了）
- 聚合检索实测："One Piece" **12.1 秒**返回 159 个来源事件、30 条结果，命中含 ws-mangakakalot / ws-1manga / ws-mangaworld（此前是 60 秒且新源全失败）
- 单源检索："One Piece" @ ws-mangakakalot **1.8 秒** 3 条
- 内读链路：目录 204 话 → 首话 6 页 → 首图 298,950 字节，全通
- 快扫：**111,250 / 230,621** 已跑，可读 2,660（1.153%）
- 新源题名检索：64,248 条待跑，已处理 384，命中 16

### 需要你知道的一个事实

同一个仓库有第二个写手在改（23:07 有一次 server.py/eading.py 的整体覆写）。我这一轮对 server.py、eading.py 的改动被覆盖过两次，靠重新补丁才对上。后续如果要我继续改核心代码，最好只留一个写手，否则会出现"改完又变回去"的情况。
