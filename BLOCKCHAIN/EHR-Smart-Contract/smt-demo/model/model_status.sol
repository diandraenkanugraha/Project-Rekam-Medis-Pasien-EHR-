// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;
// MODEL (bukan kontrak asli) untuk assert EHR.sol:355-356 di updateRecordStatus().
// Disederhanakan: struct MedicalRecord dipangkas menjadi mapping status; penjaga memakai revert("...") karena
// SMTChecker 0.8.28 tidak menghormati "revert NamaError();" (lihat smt-demo/Guards.sol). Urutan baca-cek-tulis-assert sama.
contract ModelStatus {
    enum RecordStatus { ADDED, DIAGNOSED, TREATED, DISCHARGED }
    mapping(uint256 => RecordStatus) statusOf;
    function update(uint256 _recordId, RecordStatus _newStatus) public {
        RecordStatus current = statusOf[_recordId];
        if (uint8(_newStatus) != uint8(current) + 1) revert("InvalidStatusTransition");
        statusOf[_recordId] = _newStatus;
        assert(uint8(statusOf[_recordId]) == uint8(current) + 1);
        assert(uint8(statusOf[_recordId]) <= uint8(RecordStatus.DISCHARGED));
    }
}
