// Expanding the packed map table. See goblin_map_blob.hpp for why it is packed at all.
//
// THE LAYOUT LIVES IN TWO PLACES and they have to agree: this file and tools/mapblob.py. The
// version word is the guard - the packer writes it, this refuses anything else rather than reading
// a differently-shaped record as if it were this one.
//
//   magic      'MFGD'                      4
//   version    u16                         2
//   count      u32                         4
//   strtab_len u32                         4
//   strtab     NUL-separated names         strtab_len   (index 0 is the empty name = nullptr)
//   count x record:
//     row_id        u32
//     mask          u32     bit i set = FIELD_ORDER[i] present, in that order
//     category      u8
//     lot_type      u8
//     lot_aggregate u8
//     state_show    u8      StateShow (v3; the pad byte in v2)
//     geom_slot     i16
//     name_suffix   i16
//     name_index    u16     index into strtab; 0 = none
//     cond          u16     show condition (v4; the pad in v3): low 15 bits index the table
//                           below, 1-based, 0 = none; bit 15 = a secondary copy
//     lot_id        u32
//     real_posX     f32
//     real_posZ     f32
//     state_flag    u32     the world-state rule's event flag, 0 = none (v3)
//     then, for each set mask bit in order, 4 bytes: f32 for a position field, u32 otherwise.
//   cond_count u32 (v4), then per condition: term_count u16, per term: lit_count u16, then
//     lit_count x (flag u32, on u8).

#include "goblin_map_blob.hpp"

#include "miniz.h"

#include <spdlog/spdlog.h>

#include <cstring>
#include <string>
#include <vector>

namespace goblin::generated
{

// Supplied by the generated translation unit (src/generated*/goblin_map_blob_data.cpp).
extern const unsigned char MAP_BLOB[];
extern const unsigned int MAP_BLOB_SIZE;
extern const unsigned int MAP_BLOB_RAW_SIZE;

const MapEntry *MAP_ENTRIES = nullptr;
size_t MAP_ENTRY_COUNT = 0;

namespace
{

// 3: the world-state rule (state_show, state_flag) joined the record head.
// 4: the show condition (the old pad u16) and the condition table after the records.
constexpr uint16_t kBlobVersion = 4;
constexpr size_t kRecordHead = 36;  // tools/mapblob.py RECORD_HEAD_SIZE

// The param fields any generator writes, in the packer's bit order. Adding one goes on the END in
// both this list and tools/rowsink.py, or every record after it decodes one field out of step.
enum class FieldKind : uint8_t { U32, F32 };

using Param = from::paramdef::WORLD_MAP_POINT_PARAM_ST;

struct FieldSlot
{
    // Writing through a lambda rather than a member offset: three of these are bit-fields, which
    // have no address, and the signed/unsigned width differs per field (see the paramdef).
    void (*apply)(Param &, uint32_t, float);
    FieldKind kind;
};

#define U32_FIELD(member, type)                                                                    \
    FieldSlot                                                                                      \
    {                                                                                              \
        [](Param &p, uint32_t v, float) { p.member = static_cast<type>(v); }, FieldKind::U32        \
    }
#define BIT_FIELD(member)                                                                          \
    FieldSlot                                                                                      \
    {                                                                                              \
        [](Param &p, uint32_t v, float) { p.member = (v != 0); }, FieldKind::U32                    \
    }
#define F32_FIELD(member)                                                                           \
    FieldSlot                                                                                       \
    {                                                                                               \
        [](Param &p, uint32_t, float f) { p.member = f; }, FieldKind::F32                           \
    }

// EXACTLY tools/rowsink.py's FIELDS, in that order: the packer writes bit i for FIELDS[i]. A field
// added there goes on the END here. `pad2_0` is rowsink's paramdef name for what our struct calls
// dispMask02 (the DLC map plane), which is the one name that differs between the two lists.
const FieldSlot kFields[] = {
    U32_FIELD(iconId, unsigned short),
    BIT_FIELD(dispMask00),
    BIT_FIELD(dispMask01),
    BIT_FIELD(dispMask02),
    U32_FIELD(areaNo, unsigned char),
    U32_FIELD(gridXNo, unsigned char),
    U32_FIELD(gridZNo, unsigned char),
    F32_FIELD(posX),
    F32_FIELD(posY),
    F32_FIELD(posZ),
    U32_FIELD(textId1, int),
    U32_FIELD(textId2, int),
    U32_FIELD(textId3, int),
    U32_FIELD(textDisableFlagId1, unsigned int),
    U32_FIELD(textDisableFlagId2, unsigned int),
    U32_FIELD(textDisableFlagId3, unsigned int),
    U32_FIELD(textEnableFlag2Id1, int),
    U32_FIELD(textEnableFlag2Id2, int),
    U32_FIELD(clearedEventFlagId, unsigned int),
    U32_FIELD(selectMinZoomStep, unsigned char),
};
constexpr size_t kFieldCount = sizeof(kFields) / sizeof(kFields[0]);

#undef U32_FIELD
#undef BIT_FIELD
#undef F32_FIELD

// The expanded table owns its storage for the process's life: MapEntry::object_name points into
// g_names, and goblin_inject hands &entry.data straight to the param rebuild.
std::vector<MapEntry> g_entries;
std::vector<char> g_names;
bool g_loaded = false;
// The condition table: per condition its first term (into g_cond_terms) and term count; per term
// its literal count (g_cond_term_len) and first literal (g_cond_term_first) into g_cond_lits.
struct CondRec
{
    uint32_t first_term;
    uint16_t n_terms;
};
std::vector<CondRec> g_conds;
std::vector<uint16_t> g_cond_term_len;
std::vector<uint32_t> g_cond_term_first;
std::vector<CondLit> g_cond_lits;

template <typename T> T take(const unsigned char *&p)
{
    T v{};
    std::memcpy(&v, p, sizeof(T));
    p += sizeof(T);
    return v;
}

} // namespace

bool load_map_data()
{
    if (g_loaded)
        return MAP_ENTRY_COUNT != 0;
    g_loaded = true;

    if (MAP_BLOB_SIZE == 0 || MAP_BLOB_RAW_SIZE == 0)
    {
        spdlog::error("[mapdata] the packed table is empty; no markers this session");
        return false;
    }

    std::vector<unsigned char> raw(MAP_BLOB_RAW_SIZE);
    mz_ulong out_len = MAP_BLOB_RAW_SIZE;
    if (mz_uncompress(raw.data(), &out_len, MAP_BLOB, MAP_BLOB_SIZE) != MZ_OK ||
        out_len != MAP_BLOB_RAW_SIZE)
    {
        spdlog::error("[mapdata] the packed table would not expand ({} -> {} of {} bytes); "
                      "no markers this session",
                      MAP_BLOB_SIZE, static_cast<unsigned>(out_len), MAP_BLOB_RAW_SIZE);
        return false;
    }

    const unsigned char *p = raw.data();
    const unsigned char *end = raw.data() + raw.size();
    if (std::memcmp(p, "MFGD", 4) != 0)
    {
        spdlog::error("[mapdata] the packed table has the wrong magic; no markers this session");
        return false;
    }
    p += 4;
    const uint16_t version = take<uint16_t>(p);
    if (version != kBlobVersion)
    {
        spdlog::error("[mapdata] packed table version {}, this build reads {}; no markers "
                      "this session",
                      version, kBlobVersion);
        return false;
    }
    const uint32_t count = take<uint32_t>(p);
    const uint32_t strtab_len = take<uint32_t>(p);
    if (p + strtab_len > end)
    {
        spdlog::error("[mapdata] the packed table's name block runs past its end; no markers");
        return false;
    }
    g_names.assign(reinterpret_cast<const char *>(p), reinterpret_cast<const char *>(p) + strtab_len);
    p += strtab_len;

    g_entries.clear();
    g_entries.reserve(count);
    for (uint32_t i = 0; i < count; ++i)
    {
        if (p + kRecordHead > end)
        {
            spdlog::error("[mapdata] the packed table ends mid-record at {} of {}; no markers",
                          i, count);
            g_entries.clear();
            return false;
        }
        MapEntry e{};
        e.row_id = take<uint32_t>(p);
        const uint32_t mask = take<uint32_t>(p);
        e.category = static_cast<Category>(take<uint8_t>(p));
        e.lotType = take<uint8_t>(p);
        e.lotAggregate = take<uint8_t>(p);
        const uint8_t state_show = take<uint8_t>(p);
        e.geom_slot = take<int16_t>(p);
        e.name_suffix = take<int16_t>(p);
        const uint16_t name_index = take<uint16_t>(p);
        e.cond = take<uint16_t>(p);
        e.lotId = take<uint32_t>(p);
        e.real_posX = take<float>(p);
        e.real_posZ = take<float>(p);
        e.state_flag = take<uint32_t>(p);
        // An unknown polarity is read as no rule: showing a marker is the recoverable mistake.
        e.state_show = (e.state_flag != 0 && state_show <= static_cast<uint8_t>(StateShow::OnlyWhileOff))
                           ? static_cast<StateShow>(state_show)
                           : StateShow::Always;
        // Index 0 is the empty name: a row with no MSB object, which is most of them.
        e.object_name = (name_index != 0 && name_index < g_names.size())
                            ? &g_names[name_index]
                            : nullptr;

        for (size_t f = 0; f < kFieldCount; ++f)
        {
            if (!(mask & (1u << f)))
                continue;
            if (p + 4 > end)
            {
                spdlog::error("[mapdata] the packed table ends mid-row at {} of {}; no markers",
                              i, count);
                g_entries.clear();
                return false;
            }
            if (kFields[f].kind == FieldKind::F32)
                kFields[f].apply(e.data, 0, take<float>(p));
            else
                kFields[f].apply(e.data, take<uint32_t>(p), 0.0f);
        }
        g_entries.push_back(e);
    }

    // The condition table. Read whole or not at all: a condition the table cannot back is dropped
    // from its rows (shown without it), never read half.
    g_conds.clear();
    g_cond_term_len.clear();
    g_cond_term_first.clear();
    g_cond_lits.clear();
    bool cond_ok = p + 4 <= end;
    const uint32_t n_cond = cond_ok ? take<uint32_t>(p) : 0;
    for (uint32_t c = 0; cond_ok && c < n_cond; ++c)
    {
        if (p + 2 > end) { cond_ok = false; break; }
        const uint16_t n_terms = take<uint16_t>(p);
        g_conds.push_back({static_cast<uint32_t>(g_cond_term_len.size()), n_terms});
        for (uint16_t t = 0; t < n_terms; ++t)
        {
            if (p + 2 > end) { cond_ok = false; break; }
            const uint16_t n_lits = take<uint16_t>(p);
            if (p + static_cast<size_t>(n_lits) * 5 > end) { cond_ok = false; break; }
            g_cond_term_len.push_back(n_lits);
            g_cond_term_first.push_back(static_cast<uint32_t>(g_cond_lits.size()));
            for (uint16_t l = 0; l < n_lits; ++l)
            {
                const uint32_t flag = take<uint32_t>(p);
                const uint8_t on = take<uint8_t>(p);
                g_cond_lits.push_back({flag, on != 0});
            }
        }
    }
    size_t conditioned = 0, dropped = 0;
    for (MapEntry &e : g_entries)
    {
        const uint16_t idx = e.cond & kCondIndexMask;
        if (idx == 0) continue;
        if (!cond_ok || idx > g_conds.size())
        {
            e.cond = 0;
            ++dropped;
        }
        else
            ++conditioned;
    }
    if (!cond_ok)
    {
        spdlog::error("[mapdata] the condition table is cut short; {} markers shown without their "
                      "condition", dropped);
        g_conds.clear();
    }

    MAP_ENTRIES = g_entries.data();
    MAP_ENTRY_COUNT = g_entries.size();
    size_t ruled = 0;
    for (const MapEntry &e : g_entries)
        if (e.state_show != StateShow::Always) ++ruled;
    spdlog::info("[mapdata] {} markers expanded from {} KB packed ({} KB raw), {} of them shown by "
                 "world state, {} by an NPC's condition ({} conditions)",
                 MAP_ENTRY_COUNT, MAP_BLOB_SIZE / 1024, MAP_BLOB_RAW_SIZE / 1024, ruled, conditioned,
                 g_conds.size());
    return MAP_ENTRY_COUNT != 0;
}

CondView map_condition(uint16_t cond)
{
    const uint16_t idx = cond & kCondIndexMask;
    if (idx == 0 || idx > g_conds.size()) return {nullptr, nullptr, 0};
    const CondRec &c = g_conds[idx - 1];
    if (c.n_terms == 0) return {nullptr, nullptr, 0};
    // A condition's terms, and so its literals, were read one after another: they are contiguous.
    return {g_cond_lits.data() + g_cond_term_first[c.first_term], g_cond_term_len.data() + c.first_term,
            c.n_terms};
}

} // namespace goblin::generated
