"""City -> Bundesland, for forms that differ per Land (Wohngeld, Elterngeld). Owner: lane:core.

Keys are ISO 3166-2:DE codes without the "DE-" prefix. CITIES covers every German city above ~40,000 inhabitants,
all Land capitals and the larger district towns; names are matched after forms.city_key() normalisation
(lower case, ä -> ae, ß -> ss). A Land name itself ("Bayern", "Bavaria") also resolves.
"""

LAENDER = {
    "bw": "Baden-Württemberg", "by": "Bayern", "be": "Berlin", "bb": "Brandenburg", "hb": "Bremen",
    "hh": "Hamburg", "he": "Hessen", "mv": "Mecklenburg-Vorpommern", "ni": "Niedersachsen",
    "nw": "Nordrhein-Westfalen", "rp": "Rheinland-Pfalz", "sl": "Saarland", "sn": "Sachsen",
    "st": "Sachsen-Anhalt", "sh": "Schleswig-Holstein", "th": "Thüringen",
}

LAND_NAMES = {
    "baden-wuerttemberg": "bw", "baden-wurttemberg": "bw", "baden wuerttemberg": "bw", "bawue": "bw",
    "bayern": "by", "bavaria": "by", "freistaat bayern": "by",
    "berlin": "be", "brandenburg": "bb", "bremen": "hb", "freie hansestadt bremen": "hb",
    "hamburg": "hh", "freie und hansestadt hamburg": "hh", "hessen": "he", "hesse": "he",
    "mecklenburg-vorpommern": "mv", "mecklenburg-western pomerania": "mv", "mecklenburg vorpommern": "mv",
    "niedersachsen": "ni", "lower saxony": "ni", "nordrhein-westfalen": "nw", "north rhine-westphalia": "nw",
    "nordrhein westfalen": "nw", "nrw": "nw", "rheinland-pfalz": "rp", "rhineland-palatinate": "rp",
    "saarland": "sl", "sachsen": "sn", "saxony": "sn", "freistaat sachsen": "sn", "sachsen-anhalt": "st",
    "saxony-anhalt": "st", "schleswig-holstein": "sh", "thueringen": "th", "thuringia": "th",
}

_BY_LAND = {
    "bw": "stuttgart karlsruhe mannheim freiburg freiburg-im-breisgau heidelberg ulm heilbronn pforzheim reutlingen "
          "esslingen esslingen-am-neckar ludwigsburg tuebingen villingen-schwenningen konstanz aalen sindelfingen "
          "schwaebisch-gmuend friedrichshafen offenburg goeppingen waiblingen baden-baden boeblingen heidenheim "
          "heidenheim-an-der-brenz ravensburg rastatt loerrach weinheim leonberg kornwestheim fellbach "
          "bietigheim-bissingen schwaebisch-hall nuertingen kirchheim-unter-teck singen biberach biberach-an-der-riss "
          "lahr bruchsal ettlingen kehl rottenburg rottenburg-am-neckar balingen ostfildern backnang tuttlingen "
          "sinsheim herrenberg filderstadt leinfelden-echterdingen rheinfelden weil-am-rhein waldshut-tiengen "
          "emmendingen calw freudenstadt mosbach crailsheim ellwangen bad-mergentheim wertheim schorndorf "
          "rottweil sigmaringen ehingen radolfzell ueberlingen wiesloch walldorf hockenheim schwetzingen "
          "leimen bretten buehl achern oehringen kuenzelsau",
    "by": "muenchen nuernberg augsburg regensburg ingolstadt wuerzburg fuerth erlangen bamberg bayreuth landshut "
          "aschaffenburg kempten kempten-allgaeu rosenheim neu-ulm schweinfurt passau freising straubing dachau "
          "hof kaufbeuren memmingen weiden weiden-in-der-oberpfalz amberg coburg ansbach erding germering "
          "neumarkt neumarkt-in-der-oberpfalz fuerstenfeldbruck schwabach unterschleissheim deggendorf "
          "forchheim olching friedberg kitzingen landsberg landsberg-am-lech neuburg neuburg-an-der-donau "
          "starnberg garmisch-partenkirchen lindau traunstein bad-kissingen dingolfing zirndorf herzogenaurach "
          "lauf lauf-an-der-pegnitz roth gersthofen puchheim vaterstetten ottobrunn unterhaching haar "
          "pfaffenhofen pfaffenhofen-an-der-ilm mühldorf muehldorf muehldorf-am-inn altoetting burghausen "
          "kulmbach lichtenfels kronach marktredwitz selb sonthofen fuessen bad-toelz weilheim "
          "weilheim-in-oberbayern schwandorf cham kelheim donauwoerth noerdlingen guenzburg dillingen "
          "illertissen krumbach mindelheim marktoberdorf bad-reichenhall freilassing berchtesgaden "
          "miesbach holzkirchen ebersberg grafing poing kirchheim-bei-muenchen garching eching ismaning",
    "be": "berlin",
    "bb": "potsdam cottbus brandenburg-an-der-havel frankfurt-oder frankfurt-an-der-oder oranienburg falkensee "
          "bernau bernau-bei-berlin eberswalde koenigs-wusterhausen fuerstenwalde fuerstenwalde-spree "
          "blankenfelde-mahlow teltow ludwigsfelde hennigsdorf schwedt schwedt-oder neuruppin senftenberg "
          "strausberg werder werder-havel kleinmachnow hohen-neuendorf rathenow spremberg guben stahnsdorf "
          "luebben luebbenau prenzlau wittenberge eisenhuettenstadt forst forst-lausitz finsterwalde "
          "zossen nauen velten panketal hoppegarten schoenefeld wildau gransee templin angermuende "
          "luckenwalde jueterbog belzig bad-belzig beelitz michendorf schwielowsee",
    "hb": "bremen bremerhaven",
    "hh": "hamburg",
    "he": "frankfurt frankfurt-am-main wiesbaden kassel darmstadt offenbach offenbach-am-main hanau giessen "
          "marburg fulda ruesselsheim ruesselsheim-am-main bad-homburg bad-homburg-vor-der-hoehe wetzlar "
          "oberursel oberursel-taunus rodgau dreieich bensheim hofheim hofheim-am-taunus maintal neu-isenburg "
          "langen langen-hessen limburg limburg-an-der-lahn moerfelden-walldorf dietzenbach bad-vilbel "
          "lampertheim viernheim friedberg-hessen bad-nauheim mühltal taunusstein kelkheim kelkheim-taunus "
          "baunatal griesheim heppenheim idstein bad-hersfeld eschborn weiterstadt pfungstadt "
          "gelnhausen buedingen alsfeld korbach stadtallendorf herborn dillenburg butzbach friedrichsdorf "
          "seligenstadt obertshausen muehlheim-am-main ginsheim-gustavsburg raunheim kronberg kronberg-im-taunus "
          "koenigstein koenigstein-im-taunus eltville hochheim hochheim-am-main bad-soden bad-soden-am-taunus "
          "schwalbach schwalbach-am-taunus erbach michelstadt dieburg gross-gerau gross-umstadt witzenhausen "
          "eschwege hofgeismar fritzlar homberg melsungen schluechtern",
    "mv": "rostock schwerin neubrandenburg stralsund greifswald wismar guestrow waren waren-mueritz "
          "neustrelitz parchim ribnitz-damgarten anklam wolgast pasewalk bergen bergen-auf-ruegen "
          "ludwigslust hagenow bad-doberan grevesmuehlen demmin ueckermuende teterow malchin",
    "ni": "hannover braunschweig oldenburg osnabrueck wolfsburg goettingen salzgitter hildesheim delmenhorst "
          "wilhelmshaven lueneburg celle garbsen hameln langenhagen nordhorn wolfenbuettel lingen lingen-ems "
          "peine emden cuxhaven stade melle gifhorn laatzen seevetal lehrte neustadt-am-ruebenberge "
          "goslar buxtehude barsinghausen leer leer-ostfriesland aurich cloppenburg papenburg vechta "
          "wunstorf meppen burgdorf nienburg nienburg-weser achim buchholz buchholz-in-der-nordheide "
          "uelzen ganderkesee winsen winsen-luhe stuhr weyhe bad-zwischenahn osterholz-scharmbeck "
          "verden verden-aller rotenburg rotenburg-wuemme springe northeim einbeck osterode "
          "osterode-am-harz holzminden helmstedt seesen bad-harzburg clausthal-zellerfeld varel "
          "jever norden westerstede rastede georgsmarienhuette bramsche quakenbrueck lohne "
          "damme diepholz sulingen syke soltau walsrode munster bad-fallingbostel zeven hemmingen "
          "ronnenberg sehnde pattensen gehrden isernhagen wedemark uetze edewecht wiefelstede "
          "schortens wittmund leer-ostfriesland emsdetten-ni duderstadt hann-muenden bad-pyrmont "
          "rinteln stadthagen bueckeburg bad-nenndorf",
    "nw": "koeln duesseldorf dortmund essen duisburg bochum wuppertal bielefeld bonn muenster "
          "moenchengladbach gelsenkirchen aachen krefeld oberhausen hagen hamm herne muelheim "
          "muelheim-an-der-ruhr solingen leverkusen neuss paderborn recklinghausen bottrop remscheid "
          "bergisch-gladbach moers siegen guetersloh witten iserlohn dueren ratingen luenen marl velbert "
          "minden viersen rheine troisdorf dorsten castrop-rauxel gladbeck arnsberg bocholt detmold "
          "luedenscheid lippstadt unna dinslaken herford kerpen grevenbroich bergheim dormagen wesel "
          "sankt-augustin st-augustin herten bergkamen pulheim langenfeld langenfeld-rheinland kleve "
          "frechen hattingen bad-salzuflen euskirchen ahlen meerbusch schwerte hilden menden "
          "menden-sauerland stolberg stolberg-rheinland hennef hennef-sieg gummersbach erftstadt "
          "eschweiler sindelfingen-nw wesseling hürth huerth lemgo kamen willich bornheim "
          "rheinberg emsdetten greven ibbenbueren gronau gronau-westf coesfeld duelmen soest "
          "werl kempen nettetal heinsberg geilenkirchen erkelenz juelich alsdorf herzogenrath "
          "wuerselen baesweiler monheim monheim-am-rhein haan mettmann erkrath heiligenhaus "
          "wermelskirchen radevormwald overath roesrath siegburg koenigswinter bad-honnef "
          "meckenheim rheinbach lohmar niederkassel brühl bruehl wesseling-nw zuelpich "
          "mechernich schleiden gevelsberg ennepetal schwelm sprockhoevel wetter herdecke "
          "bad-oeynhausen loehne bünde buende enger spenge vlotho porta-westfalica petershagen "
          "espelkamp luebbecke rahden bad-driburg hoexter warburg brakel delbrueck salzkotten "
          "bueren lichtenau schloss-holte-stukenbrock verl rheda-wiedenbrueck oelde beckum "
          "warendorf telgte sendenhorst hoerstel lengerich steinfurt ochtrup borken ahaus "
          "stadtlohn vreden gescher haltern haltern-am-see datteln oer-erkenschwick waltrop "
          "selm werne kamp-lintfort neukirchen-vluyn voerde hamminkeln emmerich emmerich-am-rhein "
          "goch geldern straelen xanten brilon meschede sundern olpe attendorn lennestadt "
          "kreuztal netphen hilchenbach bad-berleburg altena plettenberg werdohl schmallenberg "
          "winterberg marsberg warstein ruethen geseke erwitte anroechte",
    "rp": "mainz ludwigshafen ludwigshafen-am-rhein koblenz trier kaiserslautern worms neuwied neustadt "
          "neustadt-an-der-weinstrasse speyer frankenthal frankenthal-pfalz bad-kreuznach landau "
          "landau-in-der-pfalz pirmasens zweibruecken andernach idar-oberstein bingen bingen-am-rhein "
          "ingelheim ingelheim-am-rhein mayen lahnstein bad-neuenahr-ahrweiler germersheim schifferstadt "
          "haßloch hassloch wittlich alzey boppard diez montabaur westerburg altenkirchen betzdorf "
          "cochem simmern bitburg pruem gerolstein daun saarburg konz hermeskeil kusel kirn "
          "bad-duerkheim gruenstadt edenkoben bad-bergzabern kandel woerth woerth-am-rhein "
          "lambrecht limburgerhof mutterstadt boehl-iggelheim nieder-olm budenheim bad-ems",
    "sl": "saarbruecken neunkirchen homburg voelklingen sankt-ingbert st-ingbert saarlouis merzig "
          "st-wendel sankt-wendel blieskastel dillingen-saar lebach puettlingen dudweiler "
          "sulzbach-saar friedrichsthal ottweiler wadern",
    "sn": "leipzig dresden chemnitz zwickau plauen goerlitz freiberg bautzen pirna radebeul hoyerswerda "
          "riesa meissen grimma zittau delitzsch markkleeberg limbach-oberfrohna glauchau werdau "
          "reichenbach reichenbach-im-vogtland coswig coswig-sachsen doebeln freital annaberg-buchholz "
          "aue aue-bad-schlema crimmitschau mittweida borna kamenz weisswasser loebau oschatz "
          "torgau eilenburg wurzen schkeuditz markranstaedt taucha heidenau radeberg grossenhain "
          "marienberg stollberg oelsnitz auerbach auerbach-vogtland schneeberg hohenstein-ernstthal "
          "frankenberg flöha floeha niesky weinboehla dippoldiswalde",
    "st": "magdeburg halle halle-saale dessau dessau-rosslau lutherstadt-wittenberg wittenberg halberstadt "
          "stendal weissenfels bitterfeld-wolfen bitterfeld wolfen merseburg bernburg naumburg "
          "naumburg-saale schoenebeck wernigerode zeitz sangerhausen quedlinburg koethen "
          "koethen-anhalt aschersleben burg burg-bei-magdeburg eisleben lutherstadt-eisleben "
          "salzwedel hettstedt sandersdorf-brehna zerbst haldensleben genthin gardelegen tangermuende "
          "oschersleben wanzleben blankenburg thale leuna querfurt",
    "sh": "kiel luebeck flensburg neumuenster norderstedt elmshorn pinneberg wedel ahrensburg itzehoe "
          "geesthacht rendsburg henstedt-ulzburg reinbek bad-oldesloe schleswig husum kaltenkirchen "
          "heide bad-segeberg quickborn eckernfoerde neustadt-in-holstein buedelsdorf moelln "
          "ratzeburg schwarzenbek glinde bargteheide uetersen toenning niebuell eutin ploen preetz "
          "bad-schwartau stockelsdorf boostedt meldorf brunsbuettel wahlstedt halstenbek tornesch "
          "barmstedt westerland sylt fehmarn oldenburg-in-holstein kronshagen altenholz",
    "th": "erfurt jena gera weimar gotha nordhausen eisenach suhl muehlhausen ilmenau saalfeld "
          "saalfeld-saale altenburg sonneberg arnstadt rudolstadt bad-salzungen sondershausen "
          "apolda meiningen greiz zeulenroda zeulenroda-triebes schmalkalden leinefelde-worbis "
          "heilbad-heiligenstadt bad-langensalza soemmerda poessneck hildburghausen eisenberg "
          "schleiz lobenstein bad-lobenstein stadtroda hermsdorf kahla bad-frankenhausen",
}

CITIES = {c.replace("-", " "): land for land, names in _BY_LAND.items() for c in names.split()}


def land_of(city: str | None) -> str | None:
    """Bundesland code for a German city (or a Land name), else None. 'Leipzig' -> 'sn', 'Lüneburg' -> 'ni'."""
    from app.forms import city_key
    k = city_key(city)
    if not k:
        return None
    if k in LAND_NAMES:
        return LAND_NAMES[k]
    k = k.replace("-", " ").replace("/", " ").replace("(", " ").replace(")", " ")
    k = " ".join(k.split())
    if k in CITIES:
        return CITIES[k]
    for pre in ("stadt ", "hansestadt ", "landeshauptstadt ", "lutherstadt "):
        if k.startswith(pre) and k[len(pre):] in CITIES:
            return CITIES[k[len(pre):]]
    first = k.split(" ")[0]          # "Frankfurt am Main", "Halle (Saale)", "Freiburg im Breisgau"
    if first in CITIES and first != "frankfurt":
        return CITIES[first]
    if k.startswith("frankfurt"):
        return "bb" if "oder" in k else "he"
    return None
