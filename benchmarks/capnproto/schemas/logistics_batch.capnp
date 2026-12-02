@0xf15860313645c5fc;

using Cxx = import "/capnp/c++.capnp";
$Cxx.namespace("wb_capnp::wire");

enum ZoneKind {
  inbound @0;
  sorting @1;
  packing @2;
  outbound @3;
}

enum ParcelState {
  routed @0;
  delayed @1;
  rerouted @2;
  held @3;
}

struct KeyVal {
  key @0 :Text;
  val @1 :Text;
}

struct FacilityHeader {
  facilityId @0 :Text;
  region @1 :Text;
  firmwareRev @2 :Text;
  shiftStartUs @3 :UInt64;
  shiftEndUs @4 :UInt64;
  labels @5 :List(KeyVal);
}

struct CatalogEntry {
  id @0 :UInt32;
  code @1 :Text;
  aisle @2 :Text;
  zoneKind @3 :ZoneKind;
}

struct TransferNote {
  fromChute @0 :UInt32;
  toChute @1 :UInt32;
  distanceMm @2 :UInt32;
}

struct AuditNote {
  inspectorId @0 :UInt32;
  score @1 :Float64;
  passed @2 :Bool;
}

struct HoldNote {
  reasonCode @0 :UInt32;
  retryAfterUs @1 :UInt64;
  escalated @2 :Bool;
}

struct ParcelEvent {
  recordId @0 :UInt64;
  parentId @1 :UInt64;
  enterUs @2 :UInt64;
  dwellUs @3 :UInt64;
  catalogIdx @4 :UInt32;
  chuteId @5 :UInt32;
  tier @6 :UInt32;
  state @7 :ParcelState;
  weightKg @8 :Float64;
  priority @9 :Bool;
  barcode :union {
    some @10 :Text;
    none @11 :Void;
  }
  note :union {
    transfer @12 :TransferNote;
    audit @13 :AuditNote;
    hold @14 :HoldNote;
  }
  tags @15 :List(KeyVal);
}

struct BeltReading {
  tickUs @0 :UInt64;
  sensorIdx @1 :UInt32;
  loadGrams @2 :UInt32;
  speedMmps @3 :Float32;
  tempC @4 :Float32;
}

struct LaneBatch {
  laneId @0 :UInt32;
  laneName @1 :Text;
  active @2 :Bool;
  records @3 :List(ParcelEvent);
  readings @4 :List(BeltReading);
}

struct LogisticsBatch {
  header @0 :FacilityHeader;
  catalog @1 :List(CatalogEntry);
  lanes @2 :List(LaneBatch);
}

struct FlatReadingsBatch {
  batchId @0 :UInt64;
  facilityCode @1 :Text;
  readings @2 :List(BeltReading);
}
