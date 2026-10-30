"""Data-access layer.

Exposes :func:`get_backend` which returns the configured backend (fixture or
Oracle), and the five canonical query templates taken from the customer's
``sample_query_statement.docx``. All SQL lives here; the rest of the app builds
:class:`~app.queries.spec.QuerySpec` objects or calls backend methods — it never
concatenates SQL.
"""
from __future__ import annotations

from .spec import QuerySpec, Filter, FilterError  # noqa: F401

_backend = None


def get_backend(cfg=None):
    """Return a singleton data backend selected by configuration."""
    global _backend
    if _backend is not None:
        return _backend
    if cfg is None:
        from ..config import Config as cfg  # type: ignore
    if cfg.DATA_BACKEND == "oracle":
        from .oracle_backend import OracleBackend
        _backend = OracleBackend(cfg)
    else:
        from .fixture_backend import FixtureBackend
        _backend = FixtureBackend(cfg=cfg)
    return _backend


def reset_backend():  # for tests
    global _backend
    _backend = None


# The five canonical SELECTs, verbatim column lists, shipped as Custom Query
# templates. ``:sn`` is the bound serial-number parameter.
CANONICAL_QUERIES = {
    "testheader": {
        "label": "Test Header (Level 1) by serial",
        "sql": (
            "SELECT TESTHEADERID, SERIALNUMBER, PARTNUMBER, PRODUCTFAMILYID,\n"
            "       PRODUCTFAMILYNAME, STARTTIME, ENDTIME, OPERATION, OPERATIONID,\n"
            "       OPERATIONNAME, OPERATORID, RECIPENAME, RESULT,\n"
            "       SOFTWAREAPLICATIONNAME, SPECIFICATIONREVISION, TESTSTATION\n"
            "FROM testheader_v\n"
            "WHERE SERIALNUMBER = :sn"
        ),
    },
    "testheaderstep": {
        "label": "Test Header Step (Level 2) by serial",
        "sql": (
            "SELECT TESTHEADERSTEPID, TESTHEADERID, SERIALNUMBER, PRODUCTFAMILYNAME,\n"
            "       PARTNUMBER, OPERATIONNAME, STARTTIME, ENDTIME, FILENAME,\n"
            "       TESTSTATION, OPERATORID, RECIPENAME, RECIPEVERSION,\n"
            "       SOFTWAREAPLICATIONNAME, OPERATIONSTEPID, SEQ, STARTDATETIME,\n"
            "       ENDDATETIME, OPERATIONSTEPNAME, RESULT\n"
            "FROM testheaderstep_v\n"
            "WHERE SERIALNUMBER = :sn"
        ),
    },
    "measurement": {
        "label": "Measurement Parameter (Level 3, numeric) by serial",
        "sql": (
            "SELECT MEASUREMENTPARAMETERID, TESTHEADERSTEPID, TESTHEADERID,\n"
            "       SERIALNUMBER, PRODUCTFAMILYNAME, PARTNUMBER, OPERATIONNAME,\n"
            "       STARTTIME, ENDTIME, TESTSTATION, OPERATORID, PRODUCTID,\n"
            "       RECIPENAME, RECIPEVERSION, SOFTWAREREVISION, OPERATIONSTEPID,\n"
            "       STARTDATETIME, ENDDATETIME, OPERATIONSTEPNAME, RESULT,\n"
            "       PARAMETERID, SPECLIMIT, COMPOPERATOR, STATUS, VALUEMIN,\n"
            "       VALUEMAX, MEASUREMENTCOUNT, VALUEMEAN, SPECMIN, SPECMAX,\n"
            "       SPECSTRING, PARAMETERNAME, UNITS\n"
            "FROM measurementparameter_v\n"
            "WHERE SERIALNUMBER = :sn"
        ),
    },
    "stringparameter": {
        "label": "String Parameter (Level 3, string) by serial",
        "sql": (
            "SELECT STRINGPARAMETERID, TESTHEADERSTEPID, TESTHEADERID,\n"
            "       SERIALNUMBER, PRODUCTFAMILYNAME, PARTNUMBER, OPERATIONNAME,\n"
            "       STARTTIME, ENDTIME, TESTSTATION, OPERATORID, PRODUCTID,\n"
            "       RECIPENAME, RECIPEVERSION, SOFTWAREREVISION, OPERATIONSTEPID,\n"
            "       STARTDATETIME, ENDDATETIME, OPERATIONSTEPNAME, RESULT,\n"
            "       PARAMETERID, SPECLIMIT, COMPOPERATOR, STATUS, SPECMIN,\n"
            "       SPECMAX, SPECSTRING, PARAMETERNAME, UNITS\n"
            "FROM stringparameter_v\n"
            "WHERE SERIALNUMBER = :sn"
        ),
    },
    "imagedata": {
        "label": "Image Data (Level 3, images) by serial",
        "sql": (
            "SELECT IMAGEID, POSITION, IMAGENAME, FILENAMELONG, IMAGEDATAFILENAME,\n"
            "       ARCHIVEFILENAME, CLOB_DATA, STATUS, CREATEDDATE, LASTMODIFIEDBY,\n"
            "       LASTMODIFIEDDATE, IMAGEPARAMETERID, FILEEXIST, TESTHEADERID,\n"
            "       SERIALNUMBER, PRODUCTFAMILYNAME, PARTNUMBER, OPERATIONNAME,\n"
            "       STARTDATETIME, ENDDATETIME, TESTHEADERSTEPID, OPERATIONSTEPNAME,\n"
            "       STARTTIME, ENDTIME, TESTSTATION, OPERATORID, PRODUCTID,\n"
            "       RECIPENAME, RECIPEVERSION, SOFTWAREREVISION, TEMPERATURE,\n"
            "       OPERATIONSTEPID, RESULT\n"
            "FROM imagedata_v\n"
            "WHERE SERIALNUMBER = :sn"
        ),
    },
}


def query_templates(cfg):
    """Current dataset templates; no database lookup is needed."""
    from ..columns import TABLES
    labels = {"testheader": "Test runs", "testheaderstep": "Test steps and conditions",
              "measurement": "Numeric measurements", "stringmeasurement": "String measurement values",
              "stringparameter": "String parameter definitions", "imagedata": "Images",
              "attachmentdata": "Attachments", "arraydata": "Array metadata"}
    templates = {}
    for key, meta in TABLES.items():
        columns = [col for col in meta["columns"] if col not in {"CLOB_DATA", "ARRAYVALUE"}]
        lines = [", ".join(columns[i:i + 4]) for i in range(0, len(columns), 4)]
        view = f"{cfg.ORACLE_SCHEMA}.{meta['view']}" if cfg.ORACLE_SCHEMA and cfg.DATA_BACKEND == "oracle" else meta["view"]
        order = "STARTTIME DESC" if "STARTTIME" in columns else meta["pk"] + " ASC"
        templates[key] = {"label": labels.get(key, key),
                          "sql": "SELECT " + ",\n       ".join(lines) + f"\nFROM {view}\nWHERE SERIALNUMBER = :sn\nORDER BY {order}",
                          "binds": {"sn": "S32-2GVT91" if "S32" in cfg.PRODUCT_FAMILIES else ""}}
    return templates
