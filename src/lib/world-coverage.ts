export const MAX_ORIGINAL_LANGUAGE_LENGTH = 80;
export const MAX_COUNTRY_LENGTH = 100;

export const WORLD_REGIONS = [
  "Africa",
  "Asia",
  "Europe",
  "North America",
  "Oceania",
  "South America",
] as const;

export type WorldRegion = (typeof WORLD_REGIONS)[number];

export const ORIGINAL_LANGUAGE_TYPE_VALIDATION_MESSAGE =
  "original_language must be a string or null.";
export const ORIGINAL_LANGUAGE_LENGTH_VALIDATION_MESSAGE = `original_language must be ${MAX_ORIGINAL_LANGUAGE_LENGTH} characters or fewer.`;
export const COUNTRY_TYPE_VALIDATION_MESSAGE =
  "country must be a string or null.";
export const COUNTRY_LENGTH_VALIDATION_MESSAGE = `country must be ${MAX_COUNTRY_LENGTH} characters or fewer.`;

const IGNORED_LANGUAGE_VALUES = new Set([
  "",
  "und",
  "mul",
  "zxx",
  "mis",
  "unknown",
  "none",
  "null",
  "n/a",
  "na",
]);

const IGNORED_COUNTRY_VALUES = new Set([
  "",
  "unknown",
  "none",
  "null",
  "n/a",
  "na",
]);

// eslint-disable-next-line no-control-regex
const CONTROL_CHAR_RE = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g;

const LANGUAGE_CANONICAL_GROUPS: ReadonlyArray<
  readonly [string, readonly string[]]
> = [
  ["English", ["en", "eng", "english"]],
  ["Spanish", ["es", "spa", "spanish", "espanol", "español", "castilian"]],
  ["French", ["fr", "fre", "fra", "french", "francais", "français"]],
  ["German", ["de", "ger", "deu", "german", "deutsch"]],
  ["Italian", ["it", "ita", "italian", "italiano"]],
  ["Portuguese", ["pt", "por", "portuguese", "portugues", "português"]],
  ["Russian", ["ru", "rus", "russian"]],
  ["Japanese", ["ja", "jpn", "japanese"]],
  ["Chinese", ["zh", "chi", "zho", "chinese", "mandarin", "cantonese"]],
  ["Korean", ["ko", "kor", "korean"]],
  ["Dutch", ["nl", "dut", "nld", "dutch", "flemish"]],
  ["Polish", ["pl", "pol", "polish"]],
  ["Swedish", ["sv", "swe", "swedish"]],
  ["Turkish", ["tr", "tur", "turkish"]],
  ["Arabic", ["ar", "ara", "arabic"]],
  ["Hebrew", ["he", "heb", "iw", "hebrew"]],
  ["Czech", ["cs", "cze", "ces", "czech"]],
  ["Greek", ["el", "gre", "ell", "greek", "modern greek"]],
  ["Ancient Greek", ["grc", "ancient greek"]],
  ["Hungarian", ["hu", "hun", "hungarian"]],
  ["Romanian", ["ro", "rum", "ron", "romanian"]],
  ["Ukrainian", ["uk", "ukr", "ukrainian"]],
  ["Catalan", ["ca", "cat", "catalan"]],
  ["Indonesian", ["id", "ind", "indonesian"]],
  ["Vietnamese", ["vi", "vie", "vietnamese"]],
  ["Thai", ["th", "tha", "thai"]],
  ["Hindi", ["hi", "hin", "hindi"]],
  ["Norwegian", ["no", "nor", "nob", "nno", "norwegian", "bokmal", "nynorsk"]],
  ["Danish", ["da", "dan", "danish"]],
  ["Finnish", ["fi", "fin", "finnish"]],
  ["Icelandic", ["is", "ice", "isl", "icelandic"]],
  ["Persian", ["fa", "per", "fas", "persian", "farsi"]],
  ["Bengali", ["bn", "ben", "bengali", "bangla"]],
  ["Urdu", ["ur", "urd", "urdu"]],
  ["Tamil", ["ta", "tam", "tamil"]],
  ["Malayalam", ["ml", "mal", "malayalam"]],
  ["Marathi", ["mr", "mar", "marathi"]],
  ["Telugu", ["te", "tel", "telugu"]],
  ["Punjabi", ["pa", "pan", "punjabi"]],
  ["Swahili", ["sw", "swa", "swahili"]],
  ["Afrikaans", ["af", "afr", "afrikaans"]],
  ["Amharic", ["am", "amh", "amharic"]],
  ["Yoruba", ["yo", "yor", "yoruba"]],
  ["Irish", ["ga", "gle", "irish", "irish gaelic"]],
  ["Welsh", ["cy", "wel", "cym", "welsh"]],
  ["Scottish Gaelic", ["gd", "gla", "scottish gaelic"]],
  ["Slovak", ["sk", "slo", "slk", "slovak"]],
  ["Bulgarian", ["bg", "bul", "bulgarian"]],
  ["Croatian", ["hr", "hrv", "croatian"]],
  ["Serbian", ["sr", "srp", "serbian"]],
  ["Bosnian", ["bs", "bos", "bosnian"]],
  ["Slovenian", ["sl", "slv", "slovenian", "slovene"]],
  ["Lithuanian", ["lt", "lit", "lithuanian"]],
  ["Latvian", ["lv", "lav", "latvian"]],
  ["Estonian", ["et", "est", "estonian"]],
  ["Georgian", ["ka", "geo", "kat", "georgian"]],
  ["Armenian", ["hy", "arm", "hye", "armenian"]],
  ["Malay", ["ms", "may", "msa", "malay"]],
  ["Tagalog", ["tl", "tgl", "tagalog", "filipino", "fil"]],
  ["Yiddish", ["yi", "yid", "yiddish"]],
  ["Latin", ["la", "lat", "latin"]],
  ["Albanian", ["sq", "alb", "sqi", "albanian"]],
  ["Basque", ["eu", "baq", "eus", "basque"]],
  ["Galician", ["gl", "glg", "galician"]],
  ["Macedonian", ["mk", "mac", "mkd", "macedonian"]],
  ["Belarusian", ["be", "bel", "belarusian"]],
  ["Mongolian", ["mn", "mon", "mongolian"]],
  ["Burmese", ["my", "bur", "mya", "burmese"]],
  ["Khmer", ["km", "khm", "khmer"]],
  ["Nepali", ["ne", "nep", "nepali"]],
  ["Sinhala", ["si", "sin", "sinhala"]],
  ["Kazakh", ["kk", "kaz", "kazakh"]],
  ["Uzbek", ["uz", "uzb", "uzbek"]],
  ["Azerbaijani", ["az", "aze", "azerbaijani"]],
  ["Kurdish", ["ku", "kur", "kurdish"]],
  ["Somali", ["so", "som", "somali"]],
  ["Zulu", ["zu", "zul", "zulu"]],
  ["Maori", ["mi", "mao", "mri", "maori", "māori"]],
];

const LANGUAGE_ALIASES = new Map<string, string>();
for (const [canonical, aliases] of LANGUAGE_CANONICAL_GROUPS) {
  for (const alias of aliases) {
    LANGUAGE_ALIASES.set(alias, canonical);
  }
}

export const COMMON_LANGUAGE_OPTIONS: readonly string[] =
  LANGUAGE_CANONICAL_GROUPS.map(([canonical]) => canonical);

export const COUNTRY_TO_REGION: Readonly<Record<string, WorldRegion>> = {
  // Africa
  Algeria: "Africa",
  Angola: "Africa",
  Benin: "Africa",
  Botswana: "Africa",
  "Burkina Faso": "Africa",
  Burundi: "Africa",
  "Cabo Verde": "Africa",
  Cameroon: "Africa",
  "Central African Republic": "Africa",
  Chad: "Africa",
  Comoros: "Africa",
  "Democratic Republic of the Congo": "Africa",
  "Republic of the Congo": "Africa",
  "Cote d'Ivoire": "Africa",
  Djibouti: "Africa",
  Egypt: "Africa",
  "Equatorial Guinea": "Africa",
  Eritrea: "Africa",
  Eswatini: "Africa",
  Ethiopia: "Africa",
  Gabon: "Africa",
  Gambia: "Africa",
  Ghana: "Africa",
  Guinea: "Africa",
  "Guinea-Bissau": "Africa",
  Kenya: "Africa",
  Lesotho: "Africa",
  Liberia: "Africa",
  Libya: "Africa",
  Madagascar: "Africa",
  Malawi: "Africa",
  Mali: "Africa",
  Mauritania: "Africa",
  Mauritius: "Africa",
  Morocco: "Africa",
  Mozambique: "Africa",
  Namibia: "Africa",
  Niger: "Africa",
  Nigeria: "Africa",
  Rwanda: "Africa",
  "Sao Tome and Principe": "Africa",
  Senegal: "Africa",
  Seychelles: "Africa",
  "Sierra Leone": "Africa",
  Somalia: "Africa",
  "South Africa": "Africa",
  "South Sudan": "Africa",
  Sudan: "Africa",
  Tanzania: "Africa",
  Togo: "Africa",
  Tunisia: "Africa",
  Uganda: "Africa",
  Zambia: "Africa",
  Zimbabwe: "Africa",
  // Asia
  Afghanistan: "Asia",
  Armenia: "Asia",
  Azerbaijan: "Asia",
  Bahrain: "Asia",
  Bangladesh: "Asia",
  Bhutan: "Asia",
  Brunei: "Asia",
  Cambodia: "Asia",
  China: "Asia",
  Cyprus: "Asia",
  Georgia: "Asia",
  "Hong Kong": "Asia",
  India: "Asia",
  Indonesia: "Asia",
  Iran: "Asia",
  Iraq: "Asia",
  Israel: "Asia",
  Japan: "Asia",
  Jordan: "Asia",
  Kazakhstan: "Asia",
  Kuwait: "Asia",
  Kyrgyzstan: "Asia",
  Laos: "Asia",
  Lebanon: "Asia",
  Macau: "Asia",
  Malaysia: "Asia",
  Maldives: "Asia",
  Mongolia: "Asia",
  Myanmar: "Asia",
  Nepal: "Asia",
  "North Korea": "Asia",
  Oman: "Asia",
  Pakistan: "Asia",
  Palestine: "Asia",
  Philippines: "Asia",
  Qatar: "Asia",
  "Saudi Arabia": "Asia",
  Singapore: "Asia",
  "South Korea": "Asia",
  "Sri Lanka": "Asia",
  Syria: "Asia",
  Taiwan: "Asia",
  Tajikistan: "Asia",
  Thailand: "Asia",
  "Timor-Leste": "Asia",
  Turkey: "Asia",
  Turkmenistan: "Asia",
  "United Arab Emirates": "Asia",
  Uzbekistan: "Asia",
  Vietnam: "Asia",
  Yemen: "Asia",
  // Europe
  Albania: "Europe",
  Andorra: "Europe",
  Austria: "Europe",
  Belarus: "Europe",
  Belgium: "Europe",
  "Bosnia and Herzegovina": "Europe",
  Bulgaria: "Europe",
  Croatia: "Europe",
  "Czech Republic": "Europe",
  Denmark: "Europe",
  Estonia: "Europe",
  Finland: "Europe",
  France: "Europe",
  Germany: "Europe",
  Greece: "Europe",
  Hungary: "Europe",
  Iceland: "Europe",
  Ireland: "Europe",
  Italy: "Europe",
  Kosovo: "Europe",
  Latvia: "Europe",
  Liechtenstein: "Europe",
  Lithuania: "Europe",
  Luxembourg: "Europe",
  Malta: "Europe",
  Moldova: "Europe",
  Monaco: "Europe",
  Montenegro: "Europe",
  Netherlands: "Europe",
  "North Macedonia": "Europe",
  Norway: "Europe",
  Poland: "Europe",
  Portugal: "Europe",
  Romania: "Europe",
  Russia: "Europe",
  "San Marino": "Europe",
  Serbia: "Europe",
  Slovakia: "Europe",
  Slovenia: "Europe",
  Spain: "Europe",
  Sweden: "Europe",
  Switzerland: "Europe",
  Ukraine: "Europe",
  "United Kingdom": "Europe",
  "Vatican City": "Europe",
  // North America
  "Antigua and Barbuda": "North America",
  Bahamas: "North America",
  Barbados: "North America",
  Belize: "North America",
  Canada: "North America",
  "Costa Rica": "North America",
  Cuba: "North America",
  Dominica: "North America",
  "Dominican Republic": "North America",
  "El Salvador": "North America",
  Grenada: "North America",
  Guatemala: "North America",
  Haiti: "North America",
  Honduras: "North America",
  Jamaica: "North America",
  Mexico: "North America",
  Nicaragua: "North America",
  Panama: "North America",
  "Puerto Rico": "North America",
  "Saint Kitts and Nevis": "North America",
  "Saint Lucia": "North America",
  "Saint Vincent and the Grenadines": "North America",
  "Trinidad and Tobago": "North America",
  "United States": "North America",
  // Oceania
  Australia: "Oceania",
  Fiji: "Oceania",
  Kiribati: "Oceania",
  "Marshall Islands": "Oceania",
  Micronesia: "Oceania",
  Nauru: "Oceania",
  "New Zealand": "Oceania",
  Palau: "Oceania",
  "Papua New Guinea": "Oceania",
  Samoa: "Oceania",
  "Solomon Islands": "Oceania",
  Tonga: "Oceania",
  Tuvalu: "Oceania",
  Vanuatu: "Oceania",
  // South America
  Argentina: "South America",
  Bolivia: "South America",
  Brazil: "South America",
  Chile: "South America",
  Colombia: "South America",
  Ecuador: "South America",
  Guyana: "South America",
  Paraguay: "South America",
  Peru: "South America",
  Suriname: "South America",
  Uruguay: "South America",
  Venezuela: "South America",
};

export const COMMON_COUNTRY_OPTIONS: readonly string[] = Object.keys(
  COUNTRY_TO_REGION,
).sort((a, b) => a.localeCompare(b));

const COUNTRY_ALIASES = new Map<string, string>();
for (const name of Object.keys(COUNTRY_TO_REGION)) {
  COUNTRY_ALIASES.set(name.toLowerCase(), name);
}
const EXTRA_COUNTRY_ALIASES: ReadonlyArray<readonly [string, string]> = [
  ["us", "United States"],
  ["u.s.", "United States"],
  ["u.s.a.", "United States"],
  ["usa", "United States"],
  ["united states of america", "United States"],
  ["america", "United States"],
  ["uk", "United Kingdom"],
  ["u.k.", "United Kingdom"],
  ["gb", "United Kingdom"],
  ["gbr", "United Kingdom"],
  ["great britain", "United Kingdom"],
  ["britain", "United Kingdom"],
  ["england", "United Kingdom"],
  ["scotland", "United Kingdom"],
  ["wales", "United Kingdom"],
  ["northern ireland", "United Kingdom"],
  ["ca", "Canada"],
  ["can", "Canada"],
  ["mx", "Mexico"],
  ["mex", "Mexico"],
  ["jp", "Japan"],
  ["jpn", "Japan"],
  ["kr", "South Korea"],
  ["kor", "South Korea"],
  ["korea", "South Korea"],
  ["republic of korea", "South Korea"],
  ["kp", "North Korea"],
  ["prk", "North Korea"],
  ["cn", "China"],
  ["chn", "China"],
  ["prc", "China"],
  ["tw", "Taiwan"],
  ["twn", "Taiwan"],
  ["hk", "Hong Kong"],
  ["hkg", "Hong Kong"],
  ["in", "India"],
  ["ind", "India"],
  ["fr", "France"],
  ["fra", "France"],
  ["de", "Germany"],
  ["deu", "Germany"],
  ["es", "Spain"],
  ["esp", "Spain"],
  ["it", "Italy"],
  ["ita", "Italy"],
  ["pt", "Portugal"],
  ["prt", "Portugal"],
  ["nl", "Netherlands"],
  ["nld", "Netherlands"],
  ["the netherlands", "Netherlands"],
  ["holland", "Netherlands"],
  ["be", "Belgium"],
  ["bel", "Belgium"],
  ["ch", "Switzerland"],
  ["che", "Switzerland"],
  ["at", "Austria"],
  ["aut", "Austria"],
  ["se", "Sweden"],
  ["swe", "Sweden"],
  ["no", "Norway"],
  ["nor", "Norway"],
  ["dk", "Denmark"],
  ["dnk", "Denmark"],
  ["fi", "Finland"],
  ["fin", "Finland"],
  ["is", "Iceland"],
  ["isl", "Iceland"],
  ["ie", "Ireland"],
  ["irl", "Ireland"],
  ["pl", "Poland"],
  ["pol", "Poland"],
  ["cz", "Czech Republic"],
  ["cze", "Czech Republic"],
  ["czechia", "Czech Republic"],
  ["ru", "Russia"],
  ["rus", "Russia"],
  ["russian federation", "Russia"],
  ["ua", "Ukraine"],
  ["ukr", "Ukraine"],
  ["gr", "Greece"],
  ["grc", "Greece"],
  ["hu", "Hungary"],
  ["hun", "Hungary"],
  ["ro", "Romania"],
  ["rou", "Romania"],
  ["tr", "Turkey"],
  ["tur", "Turkey"],
  ["türkiye", "Turkey"],
  ["turkiye", "Turkey"],
  ["ir", "Iran"],
  ["irn", "Iran"],
  ["il", "Israel"],
  ["isr", "Israel"],
  ["eg", "Egypt"],
  ["egy", "Egypt"],
  ["ng", "Nigeria"],
  ["nga", "Nigeria"],
  ["za", "South Africa"],
  ["zaf", "South Africa"],
  ["ke", "Kenya"],
  ["ken", "Kenya"],
  ["gh", "Ghana"],
  ["gha", "Ghana"],
  ["et", "Ethiopia"],
  ["eth", "Ethiopia"],
  ["ma", "Morocco"],
  ["mar", "Morocco"],
  ["au", "Australia"],
  ["aus", "Australia"],
  ["nz", "New Zealand"],
  ["nzl", "New Zealand"],
  ["br", "Brazil"],
  ["bra", "Brazil"],
  ["ar", "Argentina"],
  ["arg", "Argentina"],
  ["cl", "Chile"],
  ["chl", "Chile"],
  ["co", "Colombia"],
  ["col", "Colombia"],
  ["pe", "Peru"],
  ["per", "Peru"],
  ["ve", "Venezuela"],
  ["ven", "Venezuela"],
  ["uy", "Uruguay"],
  ["ury", "Uruguay"],
  ["ec", "Ecuador"],
  ["ecu", "Ecuador"],
  ["vn", "Vietnam"],
  ["vnm", "Vietnam"],
  ["viet nam", "Vietnam"],
  ["ph", "Philippines"],
  ["phl", "Philippines"],
  ["id", "Indonesia"],
  ["idn", "Indonesia"],
  ["th", "Thailand"],
  ["tha", "Thailand"],
  ["my", "Malaysia"],
  ["mys", "Malaysia"],
  ["sg", "Singapore"],
  ["sgp", "Singapore"],
  ["pk", "Pakistan"],
  ["pak", "Pakistan"],
  ["bd", "Bangladesh"],
  ["bgd", "Bangladesh"],
  ["uae", "United Arab Emirates"],
  ["u.a.e.", "United Arab Emirates"],
  ["ivory coast", "Cote d'Ivoire"],
  ["côte d'ivoire", "Cote d'Ivoire"],
  ["cape verde", "Cabo Verde"],
  ["burma", "Myanmar"],
  ["east timor", "Timor-Leste"],
  ["swaziland", "Eswatini"],
  ["drc", "Democratic Republic of the Congo"],
  ["congo", "Republic of the Congo"],
  ["macedonia", "North Macedonia"],
  ["bosnia", "Bosnia and Herzegovina"],
];
for (const [alias, canonical] of EXTRA_COUNTRY_ALIASES) {
  COUNTRY_ALIASES.set(alias, canonical);
}

function cleanText(value: string): string {
  return value
    .replace(CONTROL_CHAR_RE, "")
    .trim()
    .replace(/\s+/g, " ");
}

export function normalizeOriginalLanguage(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const cleaned = cleanText(value);
  if (!cleaned) return null;
  const folded = cleaned.toLowerCase();
  if (IGNORED_LANGUAGE_VALUES.has(folded)) return null;
  const mapped = LANGUAGE_ALIASES.get(folded);
  if (mapped) return mapped;
  if (folded.includes("-") || folded.includes("_")) {
    const baseTag = folded.split(/[-_]/, 1)[0];
    const baseMapped = baseTag ? LANGUAGE_ALIASES.get(baseTag) : undefined;
    if (baseMapped) return baseMapped;
  }
  const bounded =
    cleaned.length > MAX_ORIGINAL_LANGUAGE_LENGTH
      ? cleaned.slice(0, MAX_ORIGINAL_LANGUAGE_LENGTH).trimEnd()
      : cleaned;
  return bounded || null;
}

export function parseOriginalLanguagePayload(
  value: unknown,
): { ok: true; value: string | null } | { ok: false; message: string } {
  if (value === null) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: ORIGINAL_LANGUAGE_TYPE_VALIDATION_MESSAGE };
  }
  const cleaned = cleanText(value);
  if (!cleaned) {
    return { ok: true, value: null };
  }
  if (cleaned.length > MAX_ORIGINAL_LANGUAGE_LENGTH) {
    return { ok: false, message: ORIGINAL_LANGUAGE_LENGTH_VALIDATION_MESSAGE };
  }
  return { ok: true, value: normalizeOriginalLanguage(cleaned) };
}

export function normalizeCountry(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const cleaned = cleanText(value);
  if (!cleaned) return null;
  const folded = cleaned.toLowerCase();
  if (IGNORED_COUNTRY_VALUES.has(folded)) return null;
  const mapped = COUNTRY_ALIASES.get(folded);
  if (mapped) return mapped;
  const bounded =
    cleaned.length > MAX_COUNTRY_LENGTH
      ? cleaned.slice(0, MAX_COUNTRY_LENGTH).trimEnd()
      : cleaned;
  return bounded || null;
}

export function parseCountryPayload(
  value: unknown,
): { ok: true; value: string | null } | { ok: false; message: string } {
  if (value === null) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: COUNTRY_TYPE_VALIDATION_MESSAGE };
  }
  const cleaned = cleanText(value);
  if (!cleaned) {
    return { ok: true, value: null };
  }
  if (cleaned.length > MAX_COUNTRY_LENGTH) {
    return { ok: false, message: COUNTRY_LENGTH_VALIDATION_MESSAGE };
  }
  return { ok: true, value: normalizeCountry(cleaned) };
}

export function countryToRegion(country: unknown): WorldRegion | null {
  const canonical = normalizeCountry(country);
  if (!canonical) return null;
  return COUNTRY_TO_REGION[canonical] ?? null;
}

export function isTranslatedBook(book: {
  translator?: string | null;
  original_language?: string | null;
}): boolean {
  if (typeof book.translator === "string" && cleanText(book.translator).length > 0) {
    return true;
  }
  const language = normalizeOriginalLanguage(book.original_language);
  return language !== null && language.toLowerCase() !== "english";
}

export function matchesWorldCoverageFilter(
  book: {
    translator?: string | null;
    original_language?: string | null;
    country?: string | null;
  },
  options: {
    translatedOnly?: boolean;
    originalLanguage?: string | null;
    country?: string | null;
    countryFamiliarity?: "all" | "new_countries" | "read_countries" | string | null;
    readCountries?: Iterable<string> | null;
  },
): boolean {
  if (options.translatedOnly && !isTranslatedBook(book)) {
    return false;
  }
  const languageFilter = normalizeOriginalLanguage(options.originalLanguage);
  if (languageFilter) {
    const itemLanguage = normalizeOriginalLanguage(book.original_language);
    if (!itemLanguage || itemLanguage.toLowerCase() !== languageFilter.toLowerCase()) {
      return false;
    }
  }
  const countryFilter = normalizeCountry(options.country);
  if (countryFilter) {
    const itemCountry = normalizeCountry(book.country);
    if (!itemCountry || itemCountry.toLowerCase() !== countryFilter.toLowerCase()) {
      return false;
    }
  }
  const familiarity =
    typeof options.countryFamiliarity === "string"
      ? options.countryFamiliarity.trim().toLowerCase()
      : "all";
  if (familiarity === "new_countries" || familiarity === "read_countries") {
    const itemCountry = normalizeCountry(book.country);
    if (!itemCountry) {
      return false;
    }
    const normalizedReadCountries = new Set<string>();
    if (options.readCountries) {
      for (const rawCountry of options.readCountries) {
        const normalized = normalizeCountry(rawCountry);
        if (normalized) {
          normalizedReadCountries.add(normalized.toLowerCase());
        }
      }
    }
    const isReadCountry = normalizedReadCountries.has(itemCountry.toLowerCase());
    if (familiarity === "new_countries" && isReadCountry) {
      return false;
    }
    if (familiarity === "read_countries" && !isReadCountry) {
      return false;
    }
  }
  return true;
}

export type WorldCoverageSourceItem = {
  translator?: string | null;
  original_language?: string | null;
  country?: string | null;
};

export type WorldCoverageBucket = {
  name: string;
  count: number;
  percentage: number;
};

export type WorldRegionSummary = {
  region: WorldRegion;
  count: number;
  percentage: number;
  distinctCountries: number;
};

export type WorldCoverageSummary = {
  totalBooks: number;
  translatedCount: number;
  translatedPercentage: number;
  languageTaggedCount: number;
  distinctLanguageCount: number;
  topLanguages: WorldCoverageBucket[];
  countryTaggedCount: number;
  distinctCountryCount: number;
  topCountries: WorldCoverageBucket[];
  regions: WorldRegionSummary[];
  coveredRegionCount: number;
  hasAnyCoverage: boolean;
};

export function computeWorldCoverageSummary(
  items: readonly WorldCoverageSourceItem[],
): WorldCoverageSummary {
  const totalBooks = items.length;
  let translatedCount = 0;
  let languageTaggedCount = 0;
  let countryTaggedCount = 0;

  const languageCounts = new Map<string, number>();
  const countryCounts = new Map<string, number>();
  const regionStats = new Map<
    WorldRegion,
    { count: number; countries: Set<string> }
  >(WORLD_REGIONS.map((region) => [region, { count: 0, countries: new Set<string>() }]));

  for (const item of items) {
    if (isTranslatedBook(item)) {
      translatedCount += 1;
    }

    const language = normalizeOriginalLanguage(item.original_language);
    if (language) {
      languageTaggedCount += 1;
      languageCounts.set(language, (languageCounts.get(language) ?? 0) + 1);
    }

    const country = normalizeCountry(item.country);
    if (country) {
      countryTaggedCount += 1;
      countryCounts.set(country, (countryCounts.get(country) ?? 0) + 1);
      const region = countryToRegion(country);
      if (region) {
        const stats = regionStats.get(region);
        if (stats) {
          stats.count += 1;
          stats.countries.add(country);
        }
      }
    }
  }

  const sortBuckets = (map: Map<string, number>): WorldCoverageBucket[] =>
    Array.from(map.entries())
      .map(([name, count]) => ({
        name,
        count,
        percentage: totalBooks > 0 ? (count / totalBooks) * 100 : 0,
      }))
      .sort((left, right) => {
        if (right.count !== left.count) {
          return right.count - left.count;
        }
        return left.name.localeCompare(right.name);
      });

  const topLanguages = sortBuckets(languageCounts).slice(0, 6);
  const topCountries = sortBuckets(countryCounts).slice(0, 6);

  const regions: WorldRegionSummary[] = WORLD_REGIONS.map((region) => {
    const stats = regionStats.get(region)!;
    return {
      region,
      count: stats.count,
      percentage:
        countryTaggedCount > 0 ? (stats.count / countryTaggedCount) * 100 : 0,
      distinctCountries: stats.countries.size,
    };
  });

  const coveredRegionCount = regions.filter((entry) => entry.count > 0).length;

  return {
    totalBooks,
    translatedCount,
    translatedPercentage:
      totalBooks > 0 ? (translatedCount / totalBooks) * 100 : 0,
    languageTaggedCount,
    distinctLanguageCount: languageCounts.size,
    topLanguages,
    countryTaggedCount,
    distinctCountryCount: countryCounts.size,
    topCountries,
    regions,
    coveredRegionCount,
    hasAnyCoverage:
      translatedCount > 0 || languageTaggedCount > 0 || countryTaggedCount > 0,
  };
}

