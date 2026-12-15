// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;
// MODEL (bukan kontrak asli) untuk assert EHR.sol:274 di registerEntity(): RS tidak boleh punya RS induk.
// Disederhanakan: struct Entity dipangkas menjadi mapping hospitalOf; hanya cabang HOSPITAL yang dimodelkan.
contract ModelRsInduk {
    enum Role { NONE, DOCTOR, HOSPITAL }
    mapping(bytes32 => bytes32) hospitalOf;
    function registerEntity(Role _role, bytes32 _hospitalId, bytes32 entityId) public {
        if (_role != Role.DOCTOR && _role != Role.HOSPITAL) revert("InvalidInput");
        if (_role == Role.HOSPITAL && _hospitalId != bytes32(0)) revert("InvalidHospital");
        hospitalOf[entityId] = _hospitalId;
        assert(_role != Role.HOSPITAL || hospitalOf[entityId] == bytes32(0));
    }
}
