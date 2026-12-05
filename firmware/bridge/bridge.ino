#include <Arduino.h>
#include <esp32-hal-alloc-ble-mem.h>
#include <esp_mac.h>
#include <nvs.h>
extern "C" {
#include <nimble/nimble_port.h>
#include <nimble/nimble_port_freertos.h>
#include <host/ble_hs.h>
#include <host/util/util.h>
#include <host/ble_gap.h>
#include <host/ble_gatt.h>
#include <host/ble_store.h>
#include <services/gap/ble_svc_gap.h>
#include <services/gatt/ble_svc_gatt.h>
void ble_store_config_init(void);
}

static const char* deviceName = "S3-iPhone-Control";
static uint16_t connection = BLE_HS_CONN_HANDLE_NONE;
static uint16_t keyboardHandle, mouseHandle;
static uint8_t ownAddressType, buttons;
static bool encrypted;
static String line;
static const uint8_t reportMap[] = {
  // Keyboard, report 1: modifier, reserved byte, six keys.
  0x05,0x01,0x09,0x06,0xa1,0x01,0x85,0x01,
  0x05,0x07,0x19,0xe0,0x29,0xe7,0x15,0x00,0x25,0x01,
  0x75,0x01,0x95,0x08,0x81,0x02,
  0x75,0x08,0x95,0x01,0x81,0x01,
  0x05,0x08,0x19,0x01,0x29,0x05,0x75,0x01,0x95,0x05,0x91,0x02,
  0x75,0x03,0x95,0x01,0x91,0x01,
  0x05,0x07,0x19,0x00,0x29,0x65,0x15,0x00,0x25,0x65,
  0x75,0x08,0x95,0x06,0x81,0x00,0xc0,
  // Mouse, report 2: buttons, signed X/Y, vertical and horizontal wheels.
  0x05,0x01,0x09,0x02,0xa1,0x01,0x85,0x02,0x09,0x01,0xa1,0x00,
  0x05,0x09,0x19,0x01,0x29,0x05,0x15,0x00,0x25,0x01,
  0x75,0x01,0x95,0x05,0x81,0x02,
  0x75,0x03,0x95,0x01,0x81,0x01,
  0x05,0x01,0x09,0x30,0x09,0x31,0x09,0x38,
  0x15,0x81,0x25,0x7f,0x75,0x08,0x95,0x03,0x81,0x06,
  0x05,0x0c,0x0a,0x38,0x02,0x15,0x81,0x25,0x7f,
  0x75,0x08,0x95,0x01,0x81,0x06,0xc0,0xc0
};
static ble_uuid16_t hidUuid = BLE_UUID16_INIT(0x1812);
static ble_uuid16_t infoUuid = BLE_UUID16_INIT(0x2a4a);
static ble_uuid16_t mapUuid = BLE_UUID16_INIT(0x2a4b);
static ble_uuid16_t controlUuid = BLE_UUID16_INIT(0x2a4c);
static ble_uuid16_t protocolUuid = BLE_UUID16_INIT(0x2a4e);
static ble_uuid16_t reportUuid = BLE_UUID16_INIT(0x2a4d);
static ble_uuid16_t referenceUuid = BLE_UUID16_INIT(0x2908);
static ble_uuid16_t deviceInfoUuid = BLE_UUID16_INIT(0x180a);
static ble_uuid16_t manufacturerUuid = BLE_UUID16_INIT(0x2a29);
static ble_uuid16_t pnpUuid = BLE_UUID16_INIT(0x2a50);
static ble_uuid16_t batteryServiceUuid = BLE_UUID16_INIT(0x180f);
static ble_uuid16_t batteryUuid = BLE_UUID16_INIT(0x2a19);
static ble_gatt_dsc_def references[3][2] = {};
static ble_gatt_chr_def hidCharacteristics[8] = {};
static ble_gatt_chr_def deviceCharacteristics[3] = {};
static ble_gatt_chr_def batteryCharacteristics[2] = {};
static ble_gatt_svc_def services[4] = {};

static int accessValue(uint16_t, uint16_t, ble_gatt_access_ctxt* context, void* argument) {
  unsigned id = uintptr_t(argument);
  if (context->op == BLE_GATT_ACCESS_OP_WRITE_CHR) return 0;
  const uint8_t hidInfo[] = {0x11,0x01,0x00,0x02};
  const uint8_t mode = 1, battery = 100;
  const uint8_t pnp[] = {0x02,0x3a,0x30,0x01,0x40,0x00,0x01};
  const uint8_t refs[][2] = {{1,1},{1,2},{2,1}};
  const uint8_t empty[8] = {};
  const void* data = empty;
  size_t length = sizeof(empty);
  switch (id) {
    case 1: data=hidInfo; length=sizeof(hidInfo); break;
    case 2: data=reportMap; length=sizeof(reportMap); break;
    case 3: data=&mode; length=1; break;
    case 4: length=1; break;
    case 6: length=1; break;
    case 7: length=5; break;
    case 8: data="ESP32"; length=5; break;
    case 9: data=pnp; length=sizeof(pnp); break;
    case 10: data=&battery; length=1; break;
    case 100: case 101: case 102: data=refs[id-100]; length=2; break;
  }
  return os_mbuf_append(context->om, data, length) == 0 ? 0 : BLE_ATT_ERR_INSUFFICIENT_RES;
}

static void characteristic(ble_gatt_chr_def& value, ble_uuid16_t& uuid,
                           unsigned id, uint16_t flags, uint16_t* handle = nullptr) {
  value.uuid = &uuid.u;
  value.access_cb = accessValue;
  value.arg = reinterpret_cast<void*>(uintptr_t(id));
  value.flags = flags;
  value.val_handle = handle;
}

static void buildServices() {
  for (unsigned i=0; i<3; ++i) {
    references[i][0].uuid = &referenceUuid.u;
    references[i][0].att_flags = BLE_ATT_F_READ;
    references[i][0].access_cb = accessValue;
    references[i][0].arg = reinterpret_cast<void*>(uintptr_t(100+i));
  }
  characteristic(hidCharacteristics[0],infoUuid,1,BLE_GATT_CHR_F_READ);
  characteristic(hidCharacteristics[1],mapUuid,2,BLE_GATT_CHR_F_READ);
  characteristic(hidCharacteristics[2],protocolUuid,3,BLE_GATT_CHR_F_READ|BLE_GATT_CHR_F_WRITE_NO_RSP);
  characteristic(hidCharacteristics[3],controlUuid,4,BLE_GATT_CHR_F_WRITE_NO_RSP);
  characteristic(hidCharacteristics[4],reportUuid,5,BLE_GATT_CHR_F_READ|BLE_GATT_CHR_F_NOTIFY,&keyboardHandle);
  characteristic(hidCharacteristics[5],reportUuid,6,BLE_GATT_CHR_F_READ|BLE_GATT_CHR_F_WRITE|BLE_GATT_CHR_F_WRITE_NO_RSP);
  characteristic(hidCharacteristics[6],reportUuid,7,BLE_GATT_CHR_F_READ|BLE_GATT_CHR_F_NOTIFY,&mouseHandle);
  for (unsigned i=0; i<3; ++i) hidCharacteristics[4+i].descriptors=references[i];
  characteristic(deviceCharacteristics[0],manufacturerUuid,8,BLE_GATT_CHR_F_READ);
  characteristic(deviceCharacteristics[1],pnpUuid,9,BLE_GATT_CHR_F_READ);
  characteristic(batteryCharacteristics[0],batteryUuid,10,BLE_GATT_CHR_F_READ);
  services[0].type=BLE_GATT_SVC_TYPE_PRIMARY;
  services[0].uuid=&hidUuid.u;
  services[0].characteristics=hidCharacteristics;
  services[1].type=BLE_GATT_SVC_TYPE_PRIMARY;
  services[1].uuid=&deviceInfoUuid.u;
  services[1].characteristics=deviceCharacteristics;
  services[2].type=BLE_GATT_SVC_TYPE_PRIMARY;
  services[2].uuid=&batteryServiceUuid.u;
  services[2].characteristics=batteryCharacteristics;
}

static void advertise();
static int gapEvent(ble_gap_event* event, void*) {
  switch (event->type) {
    case BLE_GAP_EVENT_CONNECT:
      if(event->connect.status==0) {
        connection=event->connect.conn_handle;
        Serial.println("BLE_CONNECTED");
        Serial.printf("SECURITY_START=%d\n",ble_gap_security_initiate(connection));
      } else advertise();
      break;
    case BLE_GAP_EVENT_DISCONNECT:
      connection=BLE_HS_CONN_HANDLE_NONE; encrypted=false; buttons=0;
      Serial.println("BLE_DISCONNECTED"); advertise(); break;
    case BLE_GAP_EVENT_ENC_CHANGE: {
      ble_gap_conn_desc desc;
      if(ble_gap_conn_find(event->enc_change.conn_handle,&desc)==0) {
        encrypted=desc.sec_state.encrypted;
        Serial.printf("BLE_ENCRYPTED=%u status=%d\n",unsigned(encrypted),event->enc_change.status);
      }
      break;
    }
    case BLE_GAP_EVENT_SUBSCRIBE:
      Serial.printf("SUBSCRIBE handle=%u notify=%u\n",event->subscribe.attr_handle,event->subscribe.cur_notify);
      break;
    case BLE_GAP_EVENT_REPEAT_PAIRING: {
      ble_gap_conn_desc desc;
      if(ble_gap_conn_find(event->repeat_pairing.conn_handle,&desc)==0) ble_store_util_delete_peer(&desc.peer_id_addr);
      return BLE_GAP_REPEAT_PAIRING_RETRY;
    }
  }
  return 0;
}

static void advertise() {
  ble_hs_adv_fields fields={};
  fields.flags=BLE_HS_ADV_F_DISC_GEN|BLE_HS_ADV_F_BREDR_UNSUP;
  fields.uuids16=&hidUuid; fields.num_uuids16=1; fields.uuids16_is_complete=1;
  fields.appearance=0x03c2; fields.appearance_is_present=1;
  fields.name=reinterpret_cast<const uint8_t*>(deviceName);
  fields.name_len=strlen(deviceName); fields.name_is_complete=1;
  int rc=ble_gap_adv_set_fields(&fields);
  if(rc!=0) { Serial.printf("ADV_FIELDS_ERROR=%d\n",rc); return; }
  ble_gap_adv_params parameters={};
  parameters.conn_mode=BLE_GAP_CONN_MODE_UND;
  parameters.disc_mode=BLE_GAP_DISC_MODE_GEN;
  rc=ble_gap_adv_start(ownAddressType,nullptr,BLE_HS_FOREVER,&parameters,gapEvent,nullptr);
  Serial.printf("ADVERTISING=%d\n",rc);
}
static void onSync() {
  ble_hs_util_ensure_addr(0);
  ble_hs_id_infer_auto(0,&ownAddressType);
  advertise();
}
static void hostTask(void*) { nimble_port_run(); nimble_port_freertos_deinit(); }

static bool notify(uint16_t handle,const uint8_t* data,size_t length) {
  if(connection==BLE_HS_CONN_HANDLE_NONE || !encrypted) {
    Serial.println("ERROR_NOT_ENCRYPTED"); return false;
  }
  os_mbuf* buffer=ble_hs_mbuf_from_flat(data,length);
  if(!buffer) return false;
  int rc=ble_gatts_notify_custom(connection,handle,buffer);
  if(rc) Serial.printf("NOTIFY_ERROR=%d\n",rc);
  return rc==0;
}
static void mouse(int x,int y) {
  uint8_t report[]={buttons,uint8_t(int8_t(x)),uint8_t(int8_t(y)),0,0};
  notify(mouseHandle,report,sizeof(report));
}
static void key(uint8_t usage,uint8_t modifier=0) {
  uint8_t report[8]={modifier,0,usage,0,0,0,0,0};
  notify(keyboardHandle,report,sizeof(report)); delay(25);
  memset(report,0,sizeof(report));
  notify(keyboardHandle,report,sizeof(report)); delay(25);
}
static void text(const String& value) {
  for(unsigned i=0;i<value.length();++i) {
    char c=value[i];
    if(c>='a'&&c<='z') key(4+c-'a');
    else if(c>='A'&&c<='Z') key(4+c-'A',2);
    else if(c>='1'&&c<='9') key(30+c-'1');
    else if(c=='0') key(39);
    else if(c==' ') key(44);
    else if(c=='.') key(55);
    else if(c==',') key(54);
    else if(c=='-') key(45);
    else Serial.println("ERROR_UNSUPPORTED_CHARACTER");
  }
}
static void command(const String& value) {
  if(value=="S") {Serial.println(connection!=BLE_HS_CONN_HANDLE_NONE && encrypted ? "1":"0");return;}
  if(value.startsWith("M ")) {
    int comma=value.indexOf(',');
    if(comma<0)return;
    int x=value.substring(2,comma).toInt(),y=value.substring(comma+1).toInt();
    while(x||y) {int dx=constrain(x,-100,100),dy=constrain(y,-100,100);mouse(dx,dy);x-=dx;y-=dy;delay(12);}
  } else if(value=="C"||value=="R") {buttons=value=="C"?1:2;mouse(0,0);delay(30);buttons=0;mouse(0,0);}
  else if(value=="D") {buttons=1;mouse(0,0);}
  else if(value=="U") {buttons=0;mouse(0,0);}
  else if(value.startsWith("T ")) text(value.substring(2));
  else if(value=="K enter") key(40);
  else if(value=="K tab") key(43);
  else if(value=="K esc") key(41);
  else if(value=="K backspace") key(42);
}

void setup() {
  Serial.begin(115200);delay(1000);
  Serial.println("STARTING_NATIVE_HID");
  nvs_handle_t migration;ESP_ERROR_CHECK(nvs_open("hidfix",NVS_READWRITE,&migration));
  uint8_t version=0;nvs_get_u8(migration,"version",&version);
  if(version<3) {
    nvs_handle_t bonds;ESP_ERROR_CHECK(nvs_open("nimble_bond",NVS_READWRITE,&bonds));
    ESP_ERROR_CHECK(nvs_erase_all(bonds));ESP_ERROR_CHECK(nvs_commit(bonds));nvs_close(bonds);
    ESP_ERROR_CHECK(nvs_set_u8(migration,"version",3));ESP_ERROR_CHECK(nvs_commit(migration));
  }
  nvs_close(migration);
  uint8_t mac[6];ESP_ERROR_CHECK(esp_efuse_mac_get_default(mac));
  mac[0]=(mac[0]|2)&0xfe;mac[5]^=0x24;ESP_ERROR_CHECK(esp_base_mac_addr_set(mac));
  ESP_ERROR_CHECK(nimble_port_init());
  ble_hs_cfg.sync_cb=onSync;
  ble_hs_cfg.store_status_cb=ble_store_util_status_rr;
  ble_hs_cfg.sm_io_cap=BLE_HS_IO_NO_INPUT_OUTPUT;
  ble_hs_cfg.sm_bonding=1;ble_hs_cfg.sm_mitm=0;ble_hs_cfg.sm_sc=1;
  ble_hs_cfg.sm_our_key_dist=BLE_SM_PAIR_KEY_DIST_ENC|BLE_SM_PAIR_KEY_DIST_ID;
  ble_hs_cfg.sm_their_key_dist=BLE_SM_PAIR_KEY_DIST_ENC|BLE_SM_PAIR_KEY_DIST_ID;
  ble_svc_gap_init();ble_svc_gatt_init();ble_svc_gap_device_name_set(deviceName);
  ble_svc_gap_device_appearance_set(0x03c2);
  buildServices();
  assert(ble_gatts_count_cfg(services)==0);
  assert(ble_gatts_add_svcs(services)==0);
  ble_store_config_init();
  nimble_port_freertos_init(hostTask);
  Serial.println("READY_NATIVE_HID");
}

void loop() {
  while(Serial.available()) {
    char c=Serial.read();
    if(c=='\n'||c=='\r') {
      if(line.length()) {command(line);line="";}
    } else if(line.length()<256) line+=c;
    else {line="";Serial.println("ERROR_LINE_TOO_LONG");}
  }
  delay(2);
}


