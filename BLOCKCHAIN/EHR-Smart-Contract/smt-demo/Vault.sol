// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;
// Contoh Vault dari Modul 13 (Bagian 3, Langkah 3), tanpa perubahan.
contract Vault {
    mapping(address => uint256) public balances;
    uint256 public totalSupply;

    function deposit() public payable {
        require(msg.value > 0, "Deposit harus > 0");
        balances[msg.sender] += msg.value;
        totalSupply += msg.value;
        // Invariansi Matematis: Saldo pengguna tidak boleh melebihi totalSupply
        assert(balances[msg.sender] <= totalSupply);
    }

    function withdraw(uint256 _amount) public {
        require(balances[msg.sender] >= _amount, "Saldo kurang");
        balances[msg.sender] -= _amount;
        totalSupply -= _amount;
        // Invariansi Matematis: Total supply tidak boleh negatif
        assert(totalSupply >= 0);
    }
}
