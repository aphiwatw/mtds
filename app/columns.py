"""Canonical column lists for each view.

These are taken **verbatim** from ``sample_query_statement.docx`` — the
ground-truth column set the customer queries. Upstream spellings (including
``SOFTWAREAPLICATIONNAME``) are preserved deliberately; do not "correct" them.

Each entry maps the logical table key used throughout the app to:
  - view:     the database view name (suffix ``_v``)
  - pk:       primary-key column
  - columns:  ordered "full detail" column list (the SELECT list)
  - numeric:  columns that should be coerced to numbers when present
  - datetime: columns that are timestamps
  - opaque:   columns to treat as opaque strings (never parsed as dates),
              e.g. PRODUCTID which is a malformed date in the source.
"""

TABLES = {
    "testheader": {
        "view": "testheader_v",
        "pk": "TESTHEADERID",
        "columns": [
            "TESTHEADERID", "SERIALNUMBER", "PARTNUMBER", "PRODUCTFAMILYID",
            "PRODUCTFAMILYNAME", "STARTTIME", "ENDTIME", "OPERATION",
            "OPERATIONID", "OPERATIONNAME", "OPERATORID", "RECIPENAME",
            "RESULT", "SOFTWAREAPLICATIONNAME", "SPECIFICATIONREVISION",
            "TESTSTATION",
        ],
        "numeric": {"TESTHEADERID", "PARTNUMBER", "PRODUCTFAMILYID", "OPERATIONID"},
        "datetime": {"STARTTIME", "ENDTIME"},
        "opaque": set(),
    },
    "testheaderstep": {
        "view": "testheaderstep_v",
        "pk": "TESTHEADERSTEPID",
        "columns": [
            "TESTHEADERSTEPID", "TESTHEADERID", "SERIALNUMBER",
            "PRODUCTFAMILYNAME", "PARTNUMBER", "OPERATIONNAME", "STARTTIME",
            "ENDTIME", "FILENAME", "TESTSTATION", "OPERATORID", "RECIPENAME",
            "RECIPEVERSION", "SOFTWAREAPLICATIONNAME", "OPERATIONSTEPID", "SEQ",
            "STARTDATETIME", "ENDDATETIME", "OPERATIONSTEPNAME", "RESULT",
        ],
        "numeric": {"TESTHEADERSTEPID", "TESTHEADERID", "PARTNUMBER",
                    "OPERATIONSTEPID", "SEQ"},
        "datetime": {"STARTTIME", "ENDTIME", "STARTDATETIME", "ENDDATETIME"},
        "opaque": set(),
    },
    "measurement": {
        "view": "measurementparameter_v",
        "pk": "MEASUREMENTPARAMETERID",
        "columns": [
            "MEASUREMENTPARAMETERID", "TESTHEADERSTEPID", "TESTHEADERID",
            "SERIALNUMBER", "PRODUCTFAMILYNAME", "PARTNUMBER", "OPERATIONNAME",
            "STARTTIME", "ENDTIME", "TESTSTATION", "OPERATORID", "PRODUCTID",
            "RECIPENAME", "RECIPEVERSION", "SOFTWAREREVISION", "OPERATIONSTEPID",
            "STARTDATETIME", "ENDDATETIME", "OPERATIONSTEPNAME", "RESULT",
            "PARAMETERID", "SPECLIMIT", "COMPOPERATOR", "STATUS", "VALUEMIN",
            "VALUEMAX", "MEASUREMENTCOUNT", "VALUEMEAN", "SPECMIN", "SPECMAX",
            "SPECSTRING", "PARAMETERNAME", "UNITS",
        ],
        "numeric": {"MEASUREMENTPARAMETERID", "TESTHEADERSTEPID", "TESTHEADERID",
                    "PARTNUMBER", "OPERATIONSTEPID", "PARAMETERID", "VALUEMIN",
                    "VALUEMAX", "MEASUREMENTCOUNT", "VALUEMEAN", "SPECMIN",
                    "SPECMAX", "SPECLIMIT"},
        "datetime": {"STARTTIME", "ENDTIME", "STARTDATETIME", "ENDDATETIME"},
        # PRODUCTID is sometimes a malformed date in the source -> opaque.
        "opaque": {"PRODUCTID"},
    },
    "stringparameter": {
        "view": "stringparameter_v",
        "pk": "STRINGPARAMETERID",
        "columns": [
            "STRINGPARAMETERID", "TESTHEADERSTEPID", "TESTHEADERID",
            "SERIALNUMBER", "PRODUCTFAMILYNAME", "PARTNUMBER", "OPERATIONNAME",
            "STARTTIME", "ENDTIME", "TESTSTATION", "OPERATORID", "PRODUCTID",
            "RECIPENAME", "RECIPEVERSION", "SOFTWAREREVISION", "OPERATIONSTEPID",
            "STARTDATETIME", "ENDDATETIME", "OPERATIONSTEPNAME", "RESULT",
            "PARAMETERID", "SPECLIMIT", "COMPOPERATOR", "STATUS", "SPECMIN",
            "SPECMAX", "SPECSTRING", "PARAMETERNAME", "UNITS",
        ],
        "numeric": {"STRINGPARAMETERID", "TESTHEADERSTEPID", "TESTHEADERID",
                    "PARTNUMBER", "OPERATIONSTEPID", "PARAMETERID"},
        "datetime": {"STARTTIME", "ENDTIME", "STARTDATETIME", "ENDDATETIME"},
        "opaque": {"PRODUCTID"},
    },
    "imagedata": {
        "view": "imagedata_v",
        "pk": "IMAGEID",
        "columns": [
            "IMAGEID", "POSITION", "IMAGENAME", "FILENAMELONG",
            "IMAGEDATAFILENAME", "ARCHIVEFILENAME", "CLOB_DATA", "STATUS",
            "CREATEDDATE", "LASTMODIFIEDBY", "LASTMODIFIEDDATE",
            "IMAGEPARAMETERID", "FILEEXIST", "TESTHEADERID", "SERIALNUMBER",
            "PRODUCTFAMILYNAME", "PARTNUMBER", "OPERATIONNAME", "STARTDATETIME",
            "ENDDATETIME", "TESTHEADERSTEPID", "OPERATIONSTEPNAME", "STARTTIME",
            "ENDTIME", "TESTSTATION", "OPERATORID", "PRODUCTID", "RECIPENAME",
            "RECIPEVERSION", "SOFTWAREREVISION", "TEMPERATURE", "OPERATIONSTEPID",
            "RESULT",
        ],
        "numeric": {"IMAGEID", "POSITION", "IMAGEPARAMETERID", "TESTHEADERID",
                    "PARTNUMBER", "TESTHEADERSTEPID", "TEMPERATURE",
                    "OPERATIONSTEPID"},
        "datetime": {"CREATEDDATE", "LASTMODIFIEDDATE", "STARTDATETIME",
                     "ENDDATETIME", "STARTTIME", "ENDTIME"},
        "opaque": {"PRODUCTID"},
    },
}

# Additional Explorer datasets confirmed against TDS_DATA_STRUCTURE.xlsx,
# TDS_SAMPLE_DATA.xlsx and the connected Oracle views.
TABLES["testheaderstep"]["columns"] += ["TESTTYPE", "TEMPERATURE", "SAMPLERATE", "MISCINFO", "STEPTYPE", "STEPGROUP", "CALLERFILE", "CALLERNAME", "TOTALTIME"]
TABLES["testheaderstep"]["numeric"].add("TOTALTIME")
TABLES["measurement"]["columns"] += ["CONDITIONS", "TEMPERATURE", "TESTTYPE"]
TABLES["imagedata"]["columns"].append("CONDITIONS")
TABLES.update({
    "stringmeasurement": {
        "view": "stringmeasurement_v", "pk": "STRINGMEASUREMENTID",
        "columns": ["STRINGMEASUREMENTID", "STRINGPARAMETERID", "TESTHEADERSTEPID", "TESTHEADERID", "SERIALNUMBER", "PRODUCTFAMILYNAME", "PARTNUMBER", "OPERATIONNAME", "OPERATIONSTEPNAME", "PARAMETERID", "PARAMETERNAME", "VALUESTRING", "POSITION", "UNITS", "COMPOPERATOR", "SPECSTRING", "CONDITIONS", "STATUS", "RESULT", "STARTDATETIME", "ENDDATETIME"],
        "numeric": {"STRINGMEASUREMENTID", "STRINGPARAMETERID", "TESTHEADERSTEPID", "TESTHEADERID", "PARAMETERID", "POSITION"},
        "datetime": {"STARTDATETIME", "ENDDATETIME"}, "opaque": {"PARTNUMBER"},
    },
    "attachmentdata": {
        "view": "attachmentdata_v", "pk": "ATTACHMENTID",
        "columns": ["ATTACHMENTID", "ATTACHMENTPARAMETERID", "TESTHEADERSTEPID", "TESTHEADERID", "SERIALNUMBER", "PRODUCTFAMILYNAME", "OPERATIONNAME", "OPERATIONSTEPNAME", "ATTACHMENTNAME", "ARCHIVEFILENAME", "ATTACHMENTFLENAME", "POSITION", "STATUS", "CONDITIONS"],
        "numeric": {"ATTACHMENTID", "ATTACHMENTPARAMETERID", "TESTHEADERSTEPID", "TESTHEADERID", "POSITION"},
        "datetime": set(), "opaque": set(),
    },
    "arraydata": {
        "view": "arraydata_v", "pk": "ARRAYDATAID",
        "columns": ["ARRAYDATAID", "ARRAYPARAMETERID", "TESTHEADERSTEPID", "TESTHEADERID", "SERIALNUMBER", "PRODUCTFAMILYNAME", "PARAMETERNAME", "UNITS", "ARRAYPOSITION", "ARRAYVALUE"],
        "numeric": {"ARRAYDATAID", "ARRAYPARAMETERID", "TESTHEADERSTEPID", "TESTHEADERID", "ARRAYPOSITION"},
        "datetime": set(), "opaque": set(),
    },
})

# Operation-level attributes, linked to a specific run rather than its steps.
TABLES["testheadermisc"] = {
    "view": "testheadermisc_v", "pk": "TESTHEADERMISCID",
    "columns": ["TESTHEADERMISCID", "TESTHEADERID", "SERIALNUMBER", "PRODUCTFAMILYNAME", "PARTNUMBER", "OPERATIONNAME", "TESTSTATION", "SITECODE", "SITENAME", "MISCINFO", "TESTMAPID", "PRODUCTID", "STARTTIME", "ENDTIME", "MISCDESC", "MISCVALUE", "CREATEDBY", "CREATEDDATE", "LASTMODIFIEDBY", "LASTMODIFIEDDATE"],
    "numeric": {"TESTHEADERMISCID", "TESTHEADERID", "PARTNUMBER", "SITECODE", "TESTMAPID"},
    "datetime": {"STARTTIME", "ENDTIME", "CREATEDDATE", "LASTMODIFIEDDATE"},
    "opaque": {"PRODUCTID", "MISCVALUE"},
}

# This MES table has no product-family column or unique record ID. Access it
# through exact module/chip queries, separately from the generic TDS grids.
DIODE_VIEW = "TDSMES.d_staging_diode_data"
DIODE_COLUMNS = ["LOT_NO", "DEVICE", "SERIAL_NUMBER", "LOT_NUMBER", "ITH", "S_EFF", "CENTER_WAVE", "VFWD", "RESIST", "VRVS", "SIGMA", "IOP", "PEAK_WAVE", "BW", "MPD", "SMSR", "PARDIV", "PAR_STEER", "PAR_PNT", "PERP_DIV", "PERP_PNT", "PEAK_POWER", "KINK_POWER", "KINK_CURRENT", "SHIP_DATE", "SHIP_TIME", "IOP60MW", "BOX_NUMBER", "MODULE_SERIAL_NUMBER", "IOP200MW", "LOW_PO_WAVE", "FIBERMOUNTLOT", "POP250MA", "CHIPSERIES", "WL_CURRENT1_F87", "WL_CURRENT2_F89", "DEVICE_FILE_NAME", "CREATEDBY", "CREATEDDATE", "LASTMODIFIEDBY", "LASTMODIFIEDDATE", "COC_TYPE", "WAFERID", "COC_PARTNUMBER"]
DIODE_LINK_COLUMNS = ["LOT_NO", "SERIAL_NUMBER", "MODULE_SERIAL_NUMBER", "COC_PARTNUMBER", "WAFERID", "SHIP_DATE"]

# The 13 operations in the demo product family, in nominal route order.
OPERATION_ROUTE = [
    "PHOTO_VI", "LDLENS_AA", "BCLENS_AA", "Rx_FA_AA", "Tx_FA_AA",
    "POWER_TEST_AA_POSTBAKE", "POWER_SCREEN_TEST", "ENGINE_TEST",
    "OVERLOAD_TEST", "RL_TEST", "FW_LOAD_TEST", "FW_UPGRADE_TEST",
    "BI_TEST_MODULE",
]


def table_columns(table_key: str):
    return TABLES[table_key]["columns"]


def column_type(table_key: str, col: str) -> str:
    meta = TABLES[table_key]
    if col in meta.get("opaque", set()):
        return "opaque"
    if col in meta.get("numeric", set()):
        return "numeric"
    if col in meta.get("datetime", set()):
        return "datetime"
    return "string"
