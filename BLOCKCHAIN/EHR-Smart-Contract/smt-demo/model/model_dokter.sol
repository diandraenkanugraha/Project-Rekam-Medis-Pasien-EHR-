// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;
// MODEL (bukan kontrak asli) untuk assert EHR.sol:273 di registerEntity(): dokter selalu punya RS (hospitalId != 0).
// Disederhanakan: struct Entity dipecah menjadi mapping per-field (semantik sama, jauh lebih cepat bagi solver); registerHospital
// dan registerDoctor dipisah. CATATAN JUJUR: versi satu-fungsi yang menggabungkan kedua peran belum selesai dibuktikan dalam
// batas waktu percobaan; hanya versi terpisah ini yang terbukti.
contract ModelDokter {
    enum Role { NONE, DOCTOR, HOSPITAL }
    mapping(bytes32 => bytes32) idOf;
    mapping(bytes32 => Role) roleOf;
    mapping(bytes32 => bool) verifiedOf;
    mapping(bytes32 => bytes32) hospitalOf;
    function registerHospital(bytes32 entityId) public {
        idOf[entityId] = entityId; roleOf[entityId] = Role.HOSPITAL; verifiedOf[entityId] = true; hospitalOf[entityId] = bytes32(0);
    }
    function registerDoctor(bytes32 _hospitalId, bytes32 entityId) public {
        if (idOf[_hospitalId] == bytes32(0) || roleOf[_hospitalId] != Role.HOSPITAL || !verifiedOf[_hospitalId]) revert("InvalidHospital");
        idOf[entityId] = entityId; roleOf[entityId] = Role.DOCTOR; verifiedOf[entityId] = true; hospitalOf[entityId] = _hospitalId;
        assert(hospitalOf[entityId] != bytes32(0));
    }
}
