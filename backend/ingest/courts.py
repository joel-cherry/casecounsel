"""Court names from eCourts identifiers.

The dataset's `court_name` column is empty, but every High Court case has a CNR
(Case Number Record) such as `KAHC010230392017_1_2022-11-24`. Its first four
letters identify the High Court. `court_code` ("29_3") starts with the eCourts
state code, which we use as a fallback.

The prefixes below were read from the dataset itself (milestone 2 sampling),
except UPHC (Allahabad), which did not appear in the sample.
"""

SUPREME_COURT = "Supreme Court of India"

CNR_PREFIX_TO_COURT = {
    "APHC": "High Court of Andhra Pradesh",
    "BRHC": "Patna High Court",
    "CGHC": "High Court of Chhattisgarh",
    "DLHC": "High Court of Delhi",
    "GAHC": "Gauhati High Court",
    "GJHC": "High Court of Gujarat",
    "HBHC": "High Court for the State of Telangana",
    "HCBM": "Bombay High Court",
    "HCMA": "Madras High Court",
    "HCMD": "Madras High Court (Madurai Bench)",
    "HPHC": "High Court of Himachal Pradesh",
    "JHHC": "High Court of Jharkhand",
    "JKHC": "High Court of Jammu & Kashmir and Ladakh",
    "KAHC": "High Court of Karnataka",
    "KLHC": "High Court of Kerala",
    "MLHC": "High Court of Meghalaya",
    "MNHC": "High Court of Manipur",
    "MPHC": "High Court of Madhya Pradesh",
    "ODHC": "Orissa High Court",
    "PHHC": "High Court of Punjab and Haryana",
    "RJHC": "Rajasthan High Court",
    "SKHC": "High Court of Sikkim",
    "TRHC": "High Court of Tripura",
    "UKHC": "High Court of Uttarakhand",
    "UPHC": "Allahabad High Court",
    "WBCH": "Calcutta High Court",
}

# eCourts state code (first part of court_code) -> High Court, used if the prefix is unknown.
STATE_CODE_TO_COURT = {
    "1": "High Court of Jammu & Kashmir and Ladakh",
    "2": "High Court of Himachal Pradesh",
    "3": "High Court of Punjab and Haryana",
    "5": "High Court of Uttarakhand",
    "7": "High Court of Delhi",
    "8": "Rajasthan High Court",
    "9": "Allahabad High Court",
    "10": "Patna High Court",
    "11": "High Court of Sikkim",
    "14": "High Court of Manipur",
    "16": "High Court of Tripura",
    "17": "High Court of Meghalaya",
    "18": "Gauhati High Court",
    "19": "Calcutta High Court",
    "20": "High Court of Jharkhand",
    "21": "Orissa High Court",
    "22": "High Court of Chhattisgarh",
    "23": "High Court of Madhya Pradesh",
    "24": "High Court of Gujarat",
    "27": "Bombay High Court",
    "28": "High Court of Andhra Pradesh",
    "29": "High Court of Karnataka",
    "32": "High Court of Kerala",
    "33": "Madras High Court",
    "36": "High Court for the State of Telangana",
}


def court_from_cnr(cnr: str | None, court_code: str | None = None) -> str | None:
    """Return the full court name, or None if neither identifier is recognised."""
    if cnr:
        court = CNR_PREFIX_TO_COURT.get(cnr[:4].upper())
        if court:
            return court
    if court_code:
        return STATE_CODE_TO_COURT.get(str(court_code).split("_")[0])
    return None
